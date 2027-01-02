"""The pages of the settings that hold lists: phrases, long patterns, files and projects."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QMimeData, QPoint, Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QWidget
from test_review_settings import shown, window  # noqa: F401

from flowcodr import dialogs
from flowcodr.components import Switch, explained
from flowcodr.dialogs import SettingsDialog
from flowcodr.patternfield import BLOCKS, PatternDialog, PatternEdit, found_in
from flowcodr.phraselist import PhraseList, _PhraseDelegate
from flowcodr.projectsettings import ProjectsPage
from flowcodr.rulepage import RulePage
from flowcodr.rules import LOCALS, TEXT, Rule
from flowcodr.wordpage import WordPage
from flowcodr.words import EXPRESSION, SIMILAR, WHOLE, WordGroup, meaning

LEFT = Qt.MouseButton.LeftButton
ENTER = Qt.Key.Key_Return


@pytest.fixture
def phrases(qtbot):
    found = PhraseList("Words", "Add word")
    found.note_of = lambda text: (f"<{text}>", text == "bad")
    return shown(qtbot, found)


def rows(found: PhraseList) -> list[str]:
    return [found.list.item(i).text() for i in range(found.list.count())]


# phrases


def test_enter_adds_what_was_typed_as_one_entry(qtbot, phrases):
    told = []
    phrases.edited.connect(lambda: told.append(phrases.phrases()))
    assert not phrases.list.isVisible() and not phrases.add_button.isEnabled()
    qtbot.keyClicks(phrases.field, "Blue Harbor")
    qtbot.keyClick(phrases.field, ENTER)
    assert told == [("Blue Harbor",)] and phrases.field.text() == ""
    assert phrases.list.isVisible()
    qtbot.keyClicks(phrases.field, "gull")
    qtbot.mouseClick(phrases.add_button, LEFT)
    assert phrases.phrases() == ("Blue Harbor", "gull")
    # the same again only shows where it is
    qtbot.keyClicks(phrases.field, " blue harbor ")
    qtbot.keyClick(phrases.field, ENTER)
    assert len(told) == 2 and phrases.list.currentRow() == 0
    qtbot.keyClick(phrases.field, ENTER)
    assert len(told) == 2


def test_several_lines_are_several_entries(phrases):
    QApplication.clipboard().setText("Blue Harbor\r\n\n gull \nBlue Harbor\n")
    phrases.field.paste()
    assert phrases.phrases() == ("Blue Harbor", "gull") and phrases.field.text() == ""


def test_an_entry_is_changed_in_its_row(qtbot, phrases):
    phrases.set_phrases(["Blue Harbor", "gull"])
    first = phrases.list.item(0)
    first.setText(" Red Harbor ")
    assert rows(phrases) == ["Red Harbor", "gull"]
    assert first.data(_PhraseDelegate_note()) == "<Red Harbor>"
    # an empty one, or one that is there already, goes
    first.setText("GULL")
    assert rows(phrases) == ["gull"]
    phrases.list.item(0).setText("  ")
    assert rows(phrases) == [] and not phrases.list.isVisible()


def _PhraseDelegate_note():  # noqa: N802
    from flowcodr.entries import ROLE_NOTE

    return ROLE_NOTE


def test_three_ways_to_remove_one(qtbot, phrases, menus):
    gone = []
    phrases.removed.connect(gone.append)
    phrases.set_phrases(["a", "b", "c", "bad"])
    area = phrases.list.visualItemRect(phrases.list.item(0))
    qtbot.mouseClick(phrases.list.viewport(), LEFT, pos=area.center())
    assert gone == [] and phrases.list.currentRow() == 0
    cross = _PhraseDelegate.cross(area).center()
    qtbot.mouseClick(phrases.list.viewport(), LEFT, pos=cross)
    phrases.list.setCurrentRow(0)
    qtbot.keyClick(phrases.list, Qt.Key.Key_Delete)
    opened = menus("phraselist")
    phrases._menu(phrases.list.visualItemRect(phrases.list.item(0)).center())
    edit, copy, _, remove = opened[0].actions()
    copy.trigger()
    assert QApplication.clipboard().text() == "c"
    remove.trigger()
    assert gone == ["a", "b", "c"] and rows(phrases) == ["bad"]
    phrases._menu(QPoint(5, 500))
    assert len(opened) == 1
    phrases.remove(7)
    assert not phrases.grab().isNull()


@pytest.mark.parametrize(
    ("word", "mode", "case", "told"),
    (
        ("Blue Harbor", SIMILAR, False, "BlueHarbor  blue_harbor  BLUE-HARBOR"),
        ("blue_harbor", SIMILAR, False, "BlueHarbor  BLUE-HARBOR"),
        ("Blue Harbor", SIMILAR, True, "BlueHarbor  Blue_Harbor  Blue-Harbor"),
        ("gull", SIMILAR, False, "Also inside words"),
        ("Blue Harbor", WHOLE, False, "Only as a whole"),
        ("10.0.0.1", "text", False, "Also inside words"),
        ("gu.+", EXPRESSION, False, "Expression"),
        ("?!", SIMILAR, False, ""),
    ),
)
def test_a_row_says_what_it_stands_for(word, mode, case, told):
    assert meaning(word, mode, case) == told


def test_what_a_row_promises_is_found():
    from flowcodr.words import compiled

    for case in (False, True):
        for text in meaning("Blue Harbor", SIMILAR, case).split("  "):
            assert compiled("Blue Harbor", SIMILAR, case).search(text), text


def test_a_phrase_is_private_and_its_words_are_not(qtbot, window):  # noqa: F811
    page = shown(qtbot, WordPage(window, QLabel))
    page._add()
    qtbot.keyClicks(page.words.field, "Blue Harbor")
    qtbot.keyClick(page.words.field, ENTER)
    assert page.groups()[0].words == ("Blue Harbor",)
    for text, tip in (("a blue_harbor b", "Private"), ("blue", "Fine"), ("the harbor", "Fine")):
        page.sample.setText(text)
        assert page.sample._sign.toolTip() == tip, text
    page.words.remove(0)
    assert page.groups() == () and page.list.result_text.text() == "Blue Harbor removed"
    page.list.undo_button.click()
    assert page.groups()[0].words == ("Blue Harbor",) and rows(page.words) == ["Blue Harbor"]
    page.close_jobs()


def test_rare_options_are_folded_away_until_one_is_used(qtbot, window):  # noqa: F811
    window.private_words = (WordGroup("Usual", ("a",)), WordGroup("Other", ("b",), case=True))
    page = shown(qtbot, WordPage(window, QLabel))
    assert not page.case.isVisible()
    page.list.list.setCurrentRow(1)
    assert page.case.isVisible()
    qtbot.mouseClick(page.more.button, LEFT)
    assert not page.case.isVisible()
    # the rows follow the way of comparing
    page.mode.setCurrentIndex(page.mode.findData(WHOLE))
    page._edited()
    assert page.words.list.item(0).data(_PhraseDelegate_note()) == "Only as a whole"
    page.close_jobs()


# patterns


def test_the_field_grows_with_its_pattern(qtbot):
    field = shown(qtbot, QWidget())
    edit = PatternEdit()
    edit.setParent(field)
    edit.resize(300, 30)
    edit.show()
    told = []
    edit.textEdited.connect(told.append)
    edit.setText("short")
    low = edit.height()
    edit.setText("a|" * 80)
    assert edit.height() > low and told == []
    edit.setText("a|" * 2000)
    assert edit.height() < low * 8, "a very long one scrolls"
    qtbot.keyClick(edit, ENTER)
    data = QMimeData()
    data.setText("x\ny")
    edit.setText("")
    edit.insertFromMimeData(data)
    assert edit.text() == "xy" and told[-1] == "xy"
    edit.resize(80, edit.height())
    assert edit.height() == low


def test_building_blocks_leave_their_example_marked(qtbot):
    edit = shown(qtbot, PatternEdit())
    edit.insert("[abc]")
    assert edit.textCursor().selectedText() == "abc"
    qtbot.keyClicks(edit, "xy")
    assert edit.text() == "[xy]"
    edit.setText("")
    edit.insert(r"\s+")
    assert edit.text() == r"\s+" and not edit.textCursor().hasSelection()
    for name, text in BLOCKS:
        if name and text not in "?*":
            __import__("re").compile(text)


def test_the_parts_of_an_expression_have_colors(qtbot):
    edit = shown(qtbot, PatternEdit())

    def colors() -> int:
        return len(edit.document().firstBlock().layout().formats())

    edit.setText(r"(?<!x)\b[a-z]+?$")
    assert colors() >= 5
    edit.colors.use(False)
    assert colors() == 0


def test_examples_of_several_lines():
    rule = Rule("x", r"\bconst\b", where=LOCALS)
    assert found_in(rule, "a\nconst int b;") == [(2, 0, 5)]
    assert found_in(replace(rule, where="anywhere"), "const a\n\n const b") == [
        (1, 0, 5),
        (3, 1, 5),
    ]


def test_the_larger_field(qtbot, window, menus):  # noqa: F811
    rule = Rule("Casts", r"\(int\)", where="code", unless="sizeof")
    dialog = PatternDialog(window, rule, "x = (int) y;\nz = 1;")
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.count.text() == "1 line" and len(dialog.sample.extraSelections()) == 1
    dialog.sample.setPlainText("(int) a; (int) b;\n(int) c;\nsizeof (int);")
    qtbot.waitUntil(lambda: dialog.count.text() == "2 lines")
    dialog.pattern.setText("(")
    dialog._try()
    assert dialog.problem.isVisible() and dialog.count.text() == "0 lines"
    opened = menus("patternfield")
    dialog.pattern.setText("")
    dialog._blocks_menu()
    next(a for a in opened[0].actions() if a.text().startswith("Digits")).trigger()
    dialog.kind.setCurrentIndex(dialog.kind.findData(TEXT))
    dialog.case.setChecked(False)
    dialog._try()
    changed = dialog.rule()
    assert changed == replace(rule, pattern=r"\d+", kind=TEXT, case=False)


def test_the_larger_field_changes_the_rule(qtbot, window, monkeypatch):  # noqa: F811
    page = shown(qtbot, RulePage(window, QLabel))
    before = page.list.current()

    def execute(dialog, result):
        dialog.pattern.setText("tide")
        dialog.sample.setPlainText("one\ntwo")
        return result

    monkeypatch.setattr(PatternDialog, "exec", lambda d: execute(d, QDialog.DialogCode.Rejected))
    qtbot.mouseClick(page.enlarge_button, LEFT)
    assert page.list.current() == before and page._example == "one\ntwo"
    monkeypatch.setattr(PatternDialog, "exec", lambda d: execute(d, QDialog.DialogCode.Accepted))
    page.enlarge()
    assert page.list.current().pattern == page.pattern.text() == "tide"
    page.list.set_entries([])
    page.enlarge()


# files


def test_rules_leave_and_come_back(qtbot, window, tmp_path, monkeypatch):  # noqa: F811
    page = shown(qtbot, RulePage(window, QLabel))
    path = tmp_path / "rules.json"
    name = "flowcodr.entries.QFileDialog."
    monkeypatch.setattr(name + "getSaveFileName", lambda *a: (str(path), ""))
    monkeypatch.setattr(name + "getOpenFileName", lambda *a: (str(path), ""))
    count = len(page.rules())
    page.list.export_button.click()
    assert page.list.result_text.text() == f"{count} saved in rules.json"
    page.list.import_button.click()
    assert page.list.result_text.text() == "Nothing new" and page.list.undo_button.isHidden()
    before = page.rules()
    page.list.remove()
    assert len(page.rules()) == count - 1 and page.list.result.isVisible()
    page.list.import_button.click()
    assert set(page.rules()) == set(before) and page.list.result_text.text() == "1 added"
    page.list.undo_button.click()
    assert len(page.rules()) == count - 1 and not page.list.result.isVisible()
    path.write_text("{}")
    page.list.import_button.click()
    assert "no file with rules" in page.list.result_text.text()
    monkeypatch.setattr(name + "getSaveFileName", lambda *a: (str(tmp_path / "no" / "x"), ""))
    page.list.export_button.click()
    assert page.list.result_text.text().startswith("Not saved")
    for part in ("getSaveFileName", "getOpenFileName"):
        monkeypatch.setattr(name + part, lambda *a: ("", ""))
    page.list.say("")
    page.list._import()
    page.list._export()
    assert page.list.result.isHidden()


def test_the_first_list_can_come_from_a_file(qtbot, window, tmp_path, monkeypatch):  # noqa: F811
    page = shown(qtbot, WordPage(window, QLabel))
    path = tmp_path / "Clients.txt"
    path.write_text("Blue Harbor\ngull")
    monkeypatch.setattr("flowcodr.entries.QFileDialog.getOpenFileName", lambda *a: (str(path), ""))
    button = next(b for b in page.list.start.findChildren(QWidget) if "Import" in _text(b))
    assert button.isVisible()
    button.click()
    assert page.groups() == (WordGroup("Clients", ("Blue Harbor", "gull")),)
    assert rows(page.words) == ["Blue Harbor", "gull"]
    page.close_jobs()


def _text(widget) -> str:
    return widget.text() if hasattr(widget, "text") else ""


# projects


def test_projects_are_changed_at_once(qtbot, window, repo):  # noqa: F811
    projects = window.projects
    page = shown(qtbot, ProjectsPage(window, QLabel))
    assert not page.form.isVisible()
    page.list.empty.click()
    (made,) = projects.all()
    assert made.name == "New project" and page.focusWidget() is page.name
    page.name.setText("Blue Harbor")
    page.name.editingFinished.emit()
    box = page.ticks.topLevelItem(0)
    box.setCheckState(0, Qt.CheckState.Checked)
    page.swatches.choose("#9fb0c6")
    (project,) = projects.all()
    assert (project.name, project.color) == ("Blue Harbor", "#9fb0c6")
    assert projects.members(project.id) == [str(repo)] and page.count.text() == "1 repository"
    assert page.list.list.item(0).text() == "Blue Harbor"
    box.setCheckState(0, Qt.CheckState.Unchecked)
    assert projects.members(project.id) == []


def test_a_name_has_to_be_free(qtbot, window, repo):  # noqa: F811
    projects = window.projects
    first = projects.create("Alpha", "#4f8cff", [repo])
    projects.create("Beta")
    page = shown(qtbot, ProjectsPage(window, QLabel))
    for text, words in (("beta", "Name in use"), ("  ", "Name missing")):
        page.name.setText(text)
        page.name.textEdited.emit(text)
        assert page.problem.text() == words and page.problem.isVisible()
        page.name.editingFinished.emit()
        assert projects.get(first.id).name == "Alpha"
    # everything else about it still counts
    page.swatches.choose("#9fb0c6")
    assert projects.get(first.id) == replace(first, color="#9fb0c6")
    # another name is another place in the list, and the project stays the chosen one
    page.name.setText("Zulu")
    page.name.editingFinished.emit()
    assert [p.name for p in projects.all()] == ["Beta", "Zulu"]
    assert page.list.current().name == "Zulu" and not page.problem.isVisible()
    page.list.move(-1)
    assert page.list.current().name == "Zulu"


def test_a_deleted_project_comes_back(qtbot, window, repo, monkeypatch):  # noqa: F811
    projects = window.projects
    project = projects.create("Alpha", roots=[repo])
    projects.create("Beta")
    page = shown(qtbot, ProjectsPage(window, QLabel))
    qtbot.keyClick(page.list.list, Qt.Key.Key_Delete)
    assert [p.name for p in projects.all()] == ["Beta"] and page.name.text() == "Beta"
    page.list.undo_button.click()
    assert projects.members(project.id) == [str(repo)] and page.list.current() == project
    monkeypatch.setattr("flowcodr.projectsettings.choose_color", lambda *a: "#123456")
    page.custom_button.click()
    assert projects.get(project.id).color == "#123456"
    monkeypatch.setattr("flowcodr.projectsettings.choose_color", lambda *a: "")
    page.custom_button.click()
    for _ in range(3):
        page.remove()
    assert projects.all() == [] and not page.form.isVisible()
    page.add()
    page.add()
    assert [p.name for p in projects.all()] == ["New project", "New project 2"]


# the window


def test_a_page_is_made_when_somebody_opens_it(qtbot, window):  # noqa: F811
    window.private_words = (WordGroup("Clients", ("gull",)),)
    dialog = SettingsDialog(window)
    qtbot.addWidget(dialog)
    assert dialog._parts == {}
    before = dialog.values()
    assert before["private_words"] == [window.private_words[0].dump()]
    for row, name in enumerate(dialogs.PAGES):
        dialog.categories.setCurrentRow(row)
        assert dialog.categories.item(row).text() == name
    assert len(dialog._parts) == 5
    assert dialog.values() == before, "looking at a page changes nothing"
    dialog.done(0)


def test_an_explanation_has_a_sign(qtbot):
    plain, clear = Switch("Name"), Switch("Name", "What it means")
    for switch in (plain, clear):
        shown(qtbot, switch).resize(300, 34)
    assert plain.toolTip() == "" and clear.toolTip() == clear.accessibleDescription()
    assert plain.grab().toImage() != clear.grab().toImage()
    assert clear.sizeHint().width() > plain.sizeHint().width()
    holder = explained(QLabel("Name"), "What it means")
    qtbot.addWidget(holder)
    assert holder.toolTip() == "What it means"


def test_what_is_still_typed_counts_when_the_window_closes(qtbot, window):  # noqa: F811
    dialog = SettingsDialog(window, "Private words")
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.words._add()
    qtbot.keyClicks(dialog.words.words.field, "Blue Harbor")
    dialog.done(0)
    assert dialog.values()["private_words"][0]["words"] == ("Blue Harbor",)
    dialog = SettingsDialog(window, "Projects")
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.projects.add()
    dialog.projects.name.clear()
    qtbot.keyClicks(dialog.projects.name, "Harbor")
    dialog.done(0)
    assert [project.name for project in window.projects.all()] == ["Harbor"]
