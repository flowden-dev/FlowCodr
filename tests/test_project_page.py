"""The settings of a project, edited the way a person does it, with the mouse and the keyboard."""

import pytest
from cpp_project import fill
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPlainTextEdit, QPushButton

from flowcodr import projectpage
from flowcodr.buildsetup import ROLE_KEY, Dropdown, Facts, ModeList
from flowcodr.projectpage import ListDialog, PackageDialog, ProjectPage
from flowcodr.solution import Mode
from flowcodr.solution import read as read_solution
from flowcodr.toolchain import Studio
from flowcodr.vcxproj import SETTINGS

LEFT = Qt.MouseButton.LeftButton
WARNINGS, DEFINES = "ClCompile/WarningLevel", "ClCompile/PreprocessorDefinitions"
SHARP = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Serilog" Version="4.0.0" />
  </ItemGroup>
</Project>
"""


@pytest.fixture
def page(qtbot, tmp_path):
    """The page with the two projects of a solution, at Release x64."""
    solution = read_solution(fill(tmp_path))
    studio = Studio("VS", "17.0", tmp_path, tmp_path, frozenset(("v143", "v142")))
    made = ProjectPage()
    qtbot.addWidget(made)
    made.resize(900, 700)
    made.show_solution(str(tmp_path), Facts(("app.sln",), solution, studio=studio), "Release|x64")
    made.show()
    return made


def row(page, key):
    return page._rows[key][1]


def spot(page, item, column=1) -> QPoint:
    page.tree.scrollToItem(item)
    rect = page.tree.visualItemRect(item)
    return QPoint(page.tree.columnViewportPosition(column) + 20, rect.center().y())


def click(qtbot, page, key, column=1):
    item = row(page, key)
    item.parent().setExpanded(True)
    qtbot.mouseClick(page.tree.viewport(), LEFT, pos=spot(page, item, column))


def field(page, kind):
    found = [child for child in page.tree.viewport().findChildren(kind) if child.isVisible()]
    return found[0] if found else None


# editing


def test_a_choice_is_made_in_its_row(qtbot, page):
    click(qtbot, page, WARNINGS)
    box = field(page, QComboBox)
    assert box.currentData() == "Level4" and box.itemText(0) == "Not set"
    box.setCurrentIndex(box.findData("Level3"))
    box.activated.emit(box.currentIndex())
    assert page.changes() == 1 and row(page, WARNINGS).text(1) == "Level 3"
    assert field(page, QComboBox) is None, "the field closes with the choice"


def test_a_value_that_nobody_knows_stays(qtbot, page, tmp_path):
    """A project can use a value of a newer Visual Studio."""
    path = tmp_path / "app/app.vcxproj"
    path.write_bytes(path.read_bytes().replace(b"stdcpp20", b"stdcpp99"))
    page.saved, page.files = {}, {}
    page._project_chosen()
    key = "ClCompile/LanguageStandard"
    click(qtbot, page, key)
    box = field(page, QComboBox)
    assert box.currentData() == box.currentText() == "stdcpp99"
    page.tree.setFocus()
    assert page.changes() == 0


def test_toolsets_are_those_of_this_computer(qtbot, page):
    click(qtbot, page, "Configuration/PlatformToolset")
    box = field(page, QComboBox)
    assert [box.itemText(i) for i in range(box.count())] == ["Not set", "v142", "v143"]
    page.studio = None
    setting = SETTINGS["Configuration/PlatformToolset"]
    assert page.choices(setting) == []


def test_text_is_typed_in_its_row(qtbot, page):
    def enter():
        qtbot.keyClick(field(page, QLineEdit), Qt.Key.Key_Return)
        qtbot.waitUntil(lambda: field(page, QLineEdit) is None)

    key = next(k for k, (s, _) in page._rows.items() if s.kind == "text" and "OutDir" in k)
    click(qtbot, page, key)
    line = field(page, QLineEdit)
    assert line.text().startswith("$(SolutionDir)") and line.selectedText() == line.text()
    line.setText("out\\")
    enter()
    assert row(page, key).text(1) == "out\\" and page.changes() == 1
    # the same text again is no change, and an empty one takes the line out
    click(qtbot, page, key)
    enter()
    assert page.changes() == 1
    click(qtbot, page, key)
    field(page, QLineEdit).clear()
    enter()
    assert page.changes() == 0, "what the whole project says counts again"


def test_the_keyboard_opens_groups_and_fields(qtbot, page):
    tree = page.tree
    group = tree.topLevelItem(tree.topLevelItemCount() - 3)
    tree.setCurrentItem(group)
    before = group.isExpanded()
    qtbot.keyClick(tree, Qt.Key.Key_Return)
    assert group.isExpanded() != before
    row(page, WARNINGS).parent().setExpanded(True)
    tree.setCurrentItem(row(page, WARNINGS))
    qtbot.keyClick(tree, Qt.Key.Key_Enter)
    assert field(page, QComboBox) is not None


def test_a_list_has_one_entry_in_each_line(qtbot, page, monkeypatch):
    shown = []

    def typed(dialog):
        shown.append((dialog.editor.toPlainText(), dialog.inherit.isChecked()))
        dialog.editor.setPlainText("NDEBUG\n\nFAST\n")
        dialog.inherit.setChecked(False)
        return dialog.DialogCode.Accepted

    monkeypatch.setattr(ListDialog, "exec", typed)
    click(qtbot, page, DEFINES)
    qtbot.waitUntil(lambda: bool(shown))
    assert shown == [("NDEBUG\n_CONSOLE", True)]
    assert row(page, DEFINES).text(1) == "NDEBUG; FAST" and page.changes() == 1
    # opened and confirmed without a change
    page.discard()
    monkeypatch.setattr(ListDialog, "exec", lambda dialog: dialog.DialogCode.Accepted)
    page.edit_list(page._shown(page._rows[DEFINES][0]))
    assert page.changes() == 0


def test_the_dialog_for_several_commands(qtbot):
    setting = next(s for s in SETTINGS.values() if s.kind == "lines")
    dialog = ListDialog(None, setting, "copy a b\r\ncopy c d")
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.inherit.isVisible()
    assert dialog.findChild(QPlainTextEdit).toPlainText() == "copy a b\ncopy c d"
    assert dialog.text() == "copy a b\ncopy c d"
    cancel = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Cancel")
    cancel.click()
    assert dialog.result() == dialog.DialogCode.Rejected


def test_several_configurations_at_once(qtbot, page):
    page.mode.setCurrentIndex(0)
    # Release x64 has another level than the others
    assert row(page, WARNINGS).text(1) == "Different"
    click(qtbot, page, WARNINGS)
    box = field(page, QComboBox)
    assert box.currentIndex() == -1
    page.tree.setFocus()
    assert page.changes() == 0, "leaving the field without a choice changes nothing"
    page.set_value(page._rows[WARNINGS][0], "Level1")
    assert row(page, WARNINGS).text(1) == "Level 1" and "(all configurations)" in page.message()


def test_the_menu_of_a_setting(qtbot, page, menus):
    opened = menus("projectpage")
    item = row(page, WARNINGS)
    item.parent().setExpanded(True)
    page._menu(QPoint(5, 5000))
    page._menu(spot(page, item.parent()))
    assert opened == [], "groups have none"
    page._menu(spot(page, item))
    undo, unset = opened[0].actions()
    assert not undo.isEnabled() and unset.isEnabled() and unset.text() == "Not set"
    unset.trigger()
    assert page.changes() == 1
    page._menu(spot(page, item))
    undo, unset = opened[1].actions()
    assert undo.isEnabled() and not unset.isEnabled()
    undo.trigger()
    assert page.changes() == 0


# projects


def test_a_project_that_cannot_be_read_is_named(qtbot, page, tmp_path):
    (tmp_path / "core/core.vcxproj").write_bytes(b"<Project><broken")
    page.project.setCurrentIndex(1)
    assert page.note.isVisible() and "core.vcxproj" in page.note.toolTip() + page.note.text()
    assert page.stack.currentIndex() == 1 and not page.search.isEnabled()
    page.set_value(SETTINGS[WARNINGS], "Level1")
    assert page.changes() == 0
    page.project.setCurrentIndex(0)
    assert not page.note.isVisible() and page.stack.currentIndex() == 0


def test_the_project_and_the_configuration_stay_after_a_refresh(page, tmp_path):
    page.project.setCurrentIndex(1)
    page.mode.setCurrentIndex(2)
    chosen = page.project.currentText(), page.mode.currentText()
    page.show_solution(str(tmp_path), Facts(("app.sln",), page.solution), "Release|x64")
    assert (page.project.currentText(), page.mode.currentText()) == chosen
    # a configuration the solution does not have shows all of them
    page.root = ""
    page.show_solution(str(tmp_path), Facts(("app.sln",), page.solution), "Gone|x64")
    assert page.mode.currentIndex() == 0


def test_changes_wait_while_another_repository_is_shown(page, tmp_path):
    page.set_value(page._rows[WARNINGS][0], "Level1")
    other = tmp_path / "other"
    page.show_solution(str(other), Facts((), read_solution(fill(other))))
    assert page.changes() == 0 and page.pending() == [str(tmp_path)]
    solution = read_solution(tmp_path / "app.sln")
    # somebody changed the file in the meantime
    path = tmp_path / "app/app.vcxproj"
    path.write_bytes(path.read_bytes().replace(b"stdcpp20", b"stdcpp17"))
    page.show_solution(str(tmp_path), Facts((), solution), "Release|x64")
    assert page.changes() == 1 and b"stdcpp17" in page.contents()["app/app.vcxproj"]
    page.show_solution(str(other), Facts((), read_solution(other / "app.sln")))
    page.forget([tmp_path])
    assert page.pending() == []


def test_changes_on_a_file_that_is_gone(page, tmp_path):
    page.set_value(page._rows[WARNINGS][0], "Level1")
    (tmp_path / "app/app.vcxproj").unlink()
    assert "app.vcxproj" in page.renew()
    page.discard()
    assert page.renew() == ""


def test_a_change_that_is_not_possible_says_why(page, monkeypatch):
    def refuse(*_):
        raise projectpage.PatchError("An imported file decides this.")

    monkeypatch.setattr(type(page.current_file()), "changed_for", refuse)
    page.set_value(page._rows[WARNINGS][0], "Level1")
    assert page.note.isVisible() and page.changes() == 0


def test_an_empty_group_is_not_left_behind(page):
    page.set_value(page._rows["ClCompile/TreatWarningAsError"][0], "true")
    page._undo(page._rows["ClCompile/TreatWarningAsError"][0])
    assert page.contents() == {}


def test_without_a_solution(qtbot, tmp_path):
    page = ProjectPage()
    qtbot.addWidget(page)
    page.show_solution(str(tmp_path), Facts(problem="Nothing to build"))
    assert page.empty_text.text() == "Nothing to build" and page.stack.currentIndex() == 1
    assert page._modes() == () and page.message().startswith("Change build settings")
    asked = []
    page.refresh_wanted.connect(lambda: asked.append(1))
    page.stack.widget(1).findChild(QPushButton).click()
    assert asked


# packages


@pytest.fixture
def sharp(qtbot, tmp_path):
    path = tmp_path / "hub.csproj"
    path.write_text(SHARP)
    page = ProjectPage()
    qtbot.addWidget(page)
    page.resize(900, 700)
    page.show_solution(str(tmp_path), Facts(("hub.csproj",), read_solution(path)))
    page.show()
    return page


def test_a_package_is_added_with_a_click(qtbot, sharp, monkeypatch):
    def typed(dialog):
        assert not dialog.add.isEnabled()
        dialog.name.setText("bad name")
        assert not dialog.add.isEnabled()
        dialog.name.setText(" Dapper ")
        assert dialog.add.isEnabled()
        dialog.add.click()
        return dialog.result()

    monkeypatch.setattr(PackageDialog, "exec", typed)
    sharp._packages.setExpanded(True)
    last = sharp._packages.child(sharp._packages.childCount() - 1)
    assert last.text(0) == "Add package"
    qtbot.mouseClick(sharp.tree.viewport(), LEFT, pos=spot(sharp, last, 0))
    assert sharp.tree.currentItem().text(0) == "Dapper" and sharp.changes() == 1
    assert b'<PackageReference Include="Dapper" Version="*" />' in sharp.contents()["hub.csproj"]


def test_a_removed_package_stays_in_the_list_until_the_review(sharp, menus):
    opened = menus("projectpage")
    sharp._packages.setExpanded(True)
    item = sharp._packages.child(0)
    sharp._menu(spot(sharp, item))
    opened[0].actions()[1].trigger()
    assert "Remove package" in opened[0].actions()[1].text()
    assert sharp._packages.child(0).text(0) == "Serilog" and sharp.changes() == 1
    assert b"Serilog" not in sharp.contents()["hub.csproj"]
    sharp.search.setText("serilog")
    assert not item.isHidden() and not sharp._packages.isHidden()
    sharp.search.clear()


# configurations


MODES = tuple(Mode(name, platform) for name in ("Debug", "Release") for platform in ("x64", "x86"))


@pytest.fixture
def listed(qtbot):
    made = ModeList()
    qtbot.addWidget(made)
    made.resize(240, 200)
    made.show_modes(MODES, ("Debug|x64",), "As usual")
    made.show()
    made.changes = []
    made.edited.connect(lambda: made.changes.append(made.chosen()))
    return made


def test_boxes_add_and_names_choose(qtbot, listed):
    def at(number, x):
        return QPoint(x, listed.visualItemRect(listed.item(number)).center().y())

    qtbot.mouseClick(listed.viewport(), LEFT, pos=at(3, 15))
    assert listed.chosen() == ("Debug|x64", "Release|x64"), "in the order they were added"
    listed.grab()
    qtbot.mouseClick(listed.viewport(), LEFT, pos=at(1, 15))
    assert listed.chosen() == ("Release|x64",)
    qtbot.mouseClick(listed.viewport(), LEFT, pos=at(2, 100))
    assert listed.chosen() == ("Debug|x86",)
    qtbot.mouseClick(listed.viewport(), LEFT, pos=at(0, 100))
    assert listed.chosen() == ()
    count = len(listed.changes)
    qtbot.mouseClick(listed.viewport(), LEFT, pos=QPoint(10, 190))
    qtbot.mouseClick(listed.viewport(), Qt.MouseButton.RightButton, pos=at(2, 100))
    assert len(listed.changes) == count


def test_configurations_with_the_keyboard(qtbot, listed):
    listed.setCurrentRow(3)
    qtbot.keyClick(listed, Qt.Key.Key_Space)
    assert listed.chosen() == ("Debug|x64", "Release|x64")
    qtbot.keyClick(listed, Qt.Key.Key_Down)
    qtbot.keyClick(listed, Qt.Key.Key_Return)
    assert listed.chosen() == ("Release|x86",)
    # without an entry for "as usual" something has to be built
    listed.show_modes(MODES, ("Debug|x64", "Gone|x64"))
    assert listed.item(4).text() == "Gone x64 (missing)"
    listed.toggle(listed.item(4))
    listed.toggle(listed.item(0))
    assert listed.chosen() == ("Debug|x64",) and listed.item(0).data(ROLE_KEY) == "Debug|x64"


def test_the_wheel_does_not_change_a_closed_dropdown(qtbot):
    """Scrolling down a page must not choose something else on the way."""
    box = Dropdown()
    qtbot.addWidget(box)
    box.addItems(["a", "b", "c"])
    box.show()

    def turn():
        here = QPointF(5, 5)
        event = QWheelEvent(
            here,
            here,
            QPoint(0, 0),
            QPoint(0, -120),
            LEFT & ~LEFT,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        assert event.type() == QEvent.Type.Wheel
        QApplication.sendEvent(box, event)

    box.clearFocus()
    turn()
    assert box.currentIndex() == 0
