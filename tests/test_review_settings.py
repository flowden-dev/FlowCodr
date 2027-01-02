"""The settings pages for the order of a review, for own rules and for private words: what somebody
sets there is what the review uses."""

from dataclasses import replace

import pytest
from conftest import run
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QLabel

from flowcodr.dialogs import SettingsDialog
from flowcodr.entries import EntryList
from flowcodr.moved import Moves
from flowcodr.reviewpage import ReviewPage
from flowcodr.rulepage import RulePage
from flowcodr.rules import LOCALS, PRESETS, TEXT, Rule, standard
from flowcodr.storage import Store
from flowcodr.triage import Order, Section
from flowcodr.window import MainWindow
from flowcodr.wordpage import WordPage, listed
from flowcodr.words import CHOSEN, EVERYWHERE, EXPRESSION, WordGroup

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def window(qtbot, tmp_path, repo):
    store = Store(tmp_path / "prefs")
    store.remember(repo)
    window = MainWindow(store, [])
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: window.engine is not None, timeout=10_000)
    return window


def shown(qtbot, page):
    qtbot.addWidget(page)
    page.resize(560, 800)
    page.show()
    return page


@pytest.fixture
def entries(qtbot):
    found = EntryList("Things", "thing")
    found.look = lambda entry: (entry.name, entry.files, ("flag", "warn"), not entry.pattern)
    found.switched = lambda entry, on: replace(entry, on=on)
    found.set_entries([Rule(name, "x") for name in "abc"])
    return shown(qtbot, found)


def names(found: EntryList) -> str:
    assert [found.list.item(i).text() for i in range(found.list.count())] == [
        entry.name for entry in found.entries
    ]
    return "".join(entry.name for entry in found.entries)


def test_an_entry_list_moves_adds_and_removes(qtbot, entries):
    chosen = []
    entries.chosen.connect(chosen.append)
    entries.move(1)
    assert names(entries) == "bac" and entries.row() == 1
    entries.move(5)
    assert names(entries) == "bac"
    qtbot.keyClick(entries.list, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
    assert names(entries) == "bca" and entries.current().name == "a"
    entries.add(Rule("d", "x"))
    assert names(entries) == "bcad" and entries.row() == 3
    qtbot.keyClick(entries.list, Qt.Key.Key_Delete)
    entries.remove()
    assert names(entries) == "bc" and entries.row() == 1
    entries.remove()
    entries.remove()
    assert entries.entries == [] and chosen[-1] == -1
    assert entries.empty.isVisible() and not entries.list.isVisible()
    entries.remove()
    entries.add(Rule("e", "x"))
    assert not entries.empty.isVisible() and entries.list.isVisible()


def test_an_entry_list_switches_with_a_click_and_with_space(qtbot, entries):
    rect = entries.list.visualItemRect(entries.list.item(2))
    qtbot.mouseClick(entries.list.viewport(), LEFT, pos=rect.topLeft() + QPoint(20, 16))
    assert [entry.on for entry in entries.entries] == [True, True, False]
    assert entries.row() == 0, "switching does not choose"
    qtbot.keyClick(entries.list, Qt.Key.Key_Space)
    assert not entries.entries[0].on
    qtbot.mouseClick(entries.list.viewport(), LEFT, pos=rect.center())
    assert entries.row() == 2
    assert not entries.grab().isNull()


def test_an_entry_list_follows_the_mouse(qtbot, entries):
    """What Qt does when a row is dropped somewhere else."""
    data = entries.list.model().mimeData([entries.list.model().index(0)])
    assert isinstance(data, QMimeData)
    item = entries.list.takeItem(0)
    entries.list.insertItem(2, item)
    entries._moved()
    assert names(entries) == "bca"
    assert [entries.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(3)] == [0, 1, 2]
    assert QDropEvent and QPointF


# the review


def test_the_order_comes_back_as_it_was(qtbot, window):
    order = Order(
        False,
        True,
        frozenset({"checks", "paths"}),
        "src/net",
        "tools",
        ("docs", "own:Client", *(g for g in Order().groups if g != "docs")),
        (Section("Client", "client"),),
    )
    window.review_order, window.moved_code = order, Moves(True, 6, False, True)
    page = shown(qtbot, ReviewPage(window, QLabel))
    assert page.order() == order and page.moves() == window.moved_code
    assert not page.sections_part.isEnabled()


def test_changing_the_order(qtbot, window):
    page = shown(qtbot, ReviewPage(window, QLabel))
    assert page.order() == Order() and page.moves() == Moves()
    page.signs["memory"].click()
    page.always.setText(" src/net ")
    page.dim.click()
    page.least.box.setValue(5)
    order = page.order()
    assert "memory" not in order.signs and "paths" in order.signs and order.always == "src/net"
    assert page.moves() == Moves(False, 5) and not page.moves_part.isEnabled()
    page.risky.click()
    assert not page.signs_part.isEnabled() and not page.order().risky


def test_an_own_section(qtbot, window):
    page = shown(qtbot, ReviewPage(window, QLabel))
    assert not page.form.isVisible() and not page.remove_button.isEnabled()
    page.list.list.setCurrentRow(1)
    page._add()
    assert page.form.isVisible() and page.remove_button.isEnabled()
    qtbot.keyClicks(page.name, "Client")
    qtbot.keyClicks(page.files, "client; *.lua")
    order = page.order()
    assert order.own == (Section("Client", "client; *.lua"),)
    assert order.groups[2] == "own:Client" and len(order.groups) == len(Order().groups) + 1
    # a built-in one cannot go away
    page.list.list.setCurrentRow(0)
    page._remove()
    assert len(page.order().groups) == len(order.groups)
    page.list.list.setCurrentRow(2)
    page._remove()
    assert page.order() == Order()


# rules


def test_rules_come_back_as_they_were(qtbot, window):
    rule = Rule("x", "a", "*.cs", LOCALS, TEXT, False, "hint", "b", "c", False, False, "project:9")
    window.own_rules = (rule, *standard())
    page = shown(qtbot, RulePage(window, QLabel))
    for row in range(3):
        page.list.list.setCurrentRow(row)
    assert page.rules() == window.own_rules
    page.list.list.setCurrentRow(0)
    assert page.scope.currentText() == "Removed", "its project is gone, and it says so"


def test_writing_a_rule(qtbot, window, repo):
    window.own_rules = ()
    page = shown(qtbot, RulePage(window, QLabel))
    assert not page.form.isVisible() and page.list.empty.isVisible()
    page._add_empty()
    assert page.rules() == (), "it is not complete yet"
    qtbot.keyClicks(page.name, "No goto")
    qtbot.keyClicks(page.pattern, "goto")
    page._take_files("*.cpp")
    page.scope.setCurrentIndex(page.scope.findText(repo.name))
    page.scope.activated.emit(page.scope.currentIndex())
    page.case.click()
    (rule,) = page.rules()
    assert (rule.name, rule.pattern, rule.files, rule.case) == ("No goto", "goto", "*.cpp", False)
    assert rule.scope == f"repository:{repo}"
    page.sample.setText("GOTO end;")
    assert page.sample._sign.toolTip() == "Fits"
    page.sample.setText("return;")
    assert page.sample._sign.toolTip() == "No match"


def test_a_wrong_expression_is_named_at_once(qtbot, window):
    page = shown(qtbot, RulePage(window, QLabel))
    page.pattern.setText("(")
    page._edited()
    assert page.problem.isVisible() and "Missing" in page.problem.text()
    page.sample.setText("x")
    assert not page.sample._sign.isVisible()
    page.pattern.setText("x")
    page._edited()
    assert not page.problem.isVisible()


def test_a_rule_for_functions_is_tried_inside_of_one(qtbot, window):
    page = shown(qtbot, RulePage(window, QLabel))
    page.list.list.setCurrentRow(1)
    page.sample.setText("const int size = 4;")
    assert page.sample._sign.toolTip() == "Fits"


def test_presets_and_copies(qtbot, window, menus):
    opened = menus("rulepage")
    page = shown(qtbot, RulePage(window, QLabel))
    page._add_menu()
    actions = {action.text(): action for action in opened[0].actions() if action.text()}
    assert len(actions) == len(PRESETS) + 1
    assert not actions["Pointless const"].isEnabled(), "it is on the list already"
    actions["Open task"].trigger()
    assert page.rules()[1].name == "Open task" and page.rules()[1].on
    page._duplicate()
    assert page.rules()[2].name == "Open task copy"
    page._files_menu()
    opened[1].actions()[1].trigger()
    assert page.rules()[2].files == "*.cs"


# private words


def test_words_come_back_as_they_were(qtbot, window):
    group = WordGroup(
        "x",
        ("a b", "c"),
        EXPRESSION,
        True,
        CHOSEN,
        ("o",),
        (3,),
        ("/r",),
        ("d",),
        "*.x",
        False,
        False,
        False,
    )
    window.private_words = (group, WordGroup("y", ("z",)))
    page = shown(qtbot, WordPage(window, QLabel))
    page.list.list.setCurrentRow(1)
    page.list.list.setCurrentRow(0)
    assert page.groups() == window.private_words
    assert page.chosen_button.isVisible() and page.chosen_button.text() == "2 chosen"
    page.close_jobs()


def test_the_first_list(qtbot, window):
    page = shown(qtbot, WordPage(window, QLabel))
    qtbot.mouseClick(page.list.empty, LEFT)
    assert page.groups() == (), "without a word it protects nothing"
    page.words.setPlainText("Blue harbor\n\nBlue harbor\n gull ")
    page.owners.setText("Harbor-Works, ada")
    page._edited()
    (group,) = page.groups()
    assert group.words == ("Blue harbor", "gull") and group.owners == ("Harbor-Works", "ada")
    assert group == replace(WordGroup("Private"), words=group.words, owners=group.owners)
    page.sample.setText("the BLUEHARBOR key")
    assert page.sample._sign.toolTip() == "Private"
    page.sample.setText("the harbor")
    assert page.sample._sign.toolTip() == "Fine"
    page._add()
    assert page.list.current().name == "Private 1"
    page.close_jobs()
    assert listed(" a, b ,, a") == ("a", "b")


def test_known_owners_and_places_are_offered(qtbot, window, repo, menus):
    run(repo, "remote", "add", "origin", "https://github.com/Harbor-Works/app")
    opened = menus("wordpage")
    project = window.projects.create("Tools", roots=[repo])
    window.private_words = (WordGroup("x", ("a",), scope=CHOSEN),)
    page = shown(qtbot, WordPage(window, QLabel))
    page._owners_menu()
    (owner,) = opened[0].actions()
    assert owner.text() == "Harbor-Works\t1"
    owner.trigger()
    assert page.groups()[0].owners == ("Harbor-Works",)
    page._owners_menu()
    opened[1].actions()[0].trigger()
    assert page.groups()[0].owners == ()
    page._places_menu()
    texts = {action.text(): action for action in opened[2].actions() if action.text()}
    texts["Tools"].trigger()
    texts[repo.name].trigger()
    assert page.groups()[0].projects == (project.id,)
    assert page.groups()[0].repositories == (str(repo),)
    page._take_place(project.id, "", False)
    page._take_place(None, str(repo), False)
    assert page.chosen_button.text() == "Choose"
    page.close_jobs()


def test_it_tells_which_repositories_are_protected(qtbot, window, repo):
    window.private_words = (WordGroup("x", ("a",), scope=EVERYWHERE),)
    page = shown(qtbot, WordPage(window, QLabel))
    qtbot.waitUntil(lambda: page.covered.text() == "1 of 1", timeout=5000)
    assert page.covered.toolTip() == repo.name
    page.scope.setCurrentIndex(page.scope.findData(CHOSEN))
    page._edited()
    qtbot.waitUntil(lambda: page.covered.text() == "None", timeout=5000)


def test_everything_is_saved_and_used_at_once(qtbot, window, monkeypatch):
    def execute(dialog):
        dialog.review.always.setText("src/net")
        dialog.review.skip.setChecked(True)
        dialog.rules.list.remove()
        dialog.words._add()
        dialog.words.words.setPlainText("gull")
        dialog.words.on.setChecked(False)
        dialog.done(0)

    monkeypatch.setattr(SettingsDialog, "exec", execute)
    window.settings("Private words")
    qtbot.waitUntil(lambda: bool(window.private_words), timeout=5000)
    assert window.review_order.always == "src/net" and window.moved_code.skip
    assert [rule.name for rule in window.own_rules] == ["Pointless const"]
    assert window.private_words[0].words == ("gull",) and not window.option("check_words")
    assert not window.protection("").groups
    again = MainWindow(window.store, [])
    qtbot.addWidget(again)
    assert again.review_order == window.review_order and again.moved_code == window.moved_code
    assert again.own_rules == window.own_rules and again.private_words == window.private_words
