"""The view of the builds for projects of .NET, and the choice between all and new warnings."""

import time
from dataclasses import replace
from pathlib import Path

import dotnet_project
import pytest
from PySide6.QtCore import Qt
from test_build_flow import WAIT, opened, place  # noqa: F401

from flowcodr import builder, buildview, dotnet
from flowcodr.buildlog import Problem
from flowcodr.buildmodel import Options, Report
from flowcodr.buildpage import PAGE_PROBLEMS, PAGE_PROJECT
from flowcodr.buildsetup import look_at
from flowcodr.buildview import ProblemsView
from flowcodr.catalog import SHARP_SETTINGS, Setting
from flowcodr.csproj import PACKAGE
from flowcodr.dotnet import Sdk
from flowcodr.projectpage import PackageDialog

SDK = Sdk(Path("dotnet"), ("10.0.100",))


@pytest.fixture(autouse=True)
def discard(monkeypatch):
    """Changes that are left when the window closes."""
    from PySide6.QtWidgets import QMessageBox

    answer = QMessageBox.StandardButton.Discard
    monkeypatch.setattr("flowcodr.buildpage.QMessageBox.question", lambda *_: answer)


@pytest.fixture
def sharp(place, monkeypatch):  # noqa: F811
    """A repository with a solution for .NET, on a computer that has the SDK."""
    repo = place.folder / "hub"
    repo.mkdir()
    dotnet_project.fill(repo)
    dotnet_project.commit(repo)
    place.store.remember(repo)
    monkeypatch.setattr(dotnet, "find", lambda: SDK)
    return repo


def shown(qtbot, place, repo):  # noqa: F811
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = window.build_view
    qtbot.waitUntil(
        lambda: window.idle() and not view._jobs and view.setup_page.root == str(repo), timeout=WAIT
    )
    return window, view


def test_the_setup_of_a_solution_for_dotnet(qtbot, place, sharp):  # noqa: F811
    window, view = shown(qtbot, place, sharp)
    page = view.setup_page
    assert page.studio_label.text() == "Built with" and not page.toolset.isVisibleTo(page)
    assert page.studio.currentText() == "Automatic (.NET SDK 10.0.100)"
    assert page.options_heading.text() == "dotnet" and not page.note.isVisibleTo(page)
    assert window.builds.wants(str(sharp), "test"), "the SDK is enough to test patches"
    assert view.list.rows()[0].kind == "sharp"
    # a Visual Studio can be chosen as well, and then its settings count
    page.studio.setCurrentIndex(page.studio.count() - 1)
    page.studio.activated.emit(page.studio.currentIndex())
    qtbot.waitUntil(lambda: page.facts.studio is not None, timeout=WAIT)
    assert page.options_heading.text() == "MSBuild"


def test_without_an_sdk_the_setup_says_so(sharp, monkeypatch):
    monkeypatch.setattr(dotnet, "find", lambda: None)
    monkeypatch.setattr(builder, "installed", lambda: ())
    setup = builder.proposed(sharp)
    for chosen in (setup, replace(setup, studio=dotnet.CHOSEN)):
        assert look_at(sharp, chosen, Options()).problem == "The .NET SDK is not installed"
    facts = look_at(sharp, replace(setup, studio="C:/gone"), Options())
    assert facts.problem and "SDK" not in facts.problem


def row(page, name):
    return next(item for setting, item in page._rows.values() if setting.name == name)


def test_project_settings_for_dotnet_become_a_patch(qtbot, place, sharp):  # noqa: F811
    window, view = shown(qtbot, place, sharp)
    view.pages.setCurrentIndex(PAGE_PROJECT)
    page = view.project_page
    assert [page.project.itemText(i) for i in range(page.project.count())] == [
        "App",
        "Lib",
        "Tests",
    ]
    page.mode.setCurrentIndex(0)
    assert row(page, "TargetFramework").text(1).startswith(".NET ")
    nullable = SHARP_SETTINGS["/Nullable"]
    page.set_value(nullable, "disable")
    page.set_value(Setting("Serilog", "Serilog", PACKAGE), "4.1.0")
    assert page.changes() == 2 and row(page, "Serilog").text(1) == "4.1.0"
    message = page.message()
    assert message.startswith("Change build settings of App")
    assert "- Nullable types: Off (all configurations)" in message
    assert "- Serilog: 4.1.0 (all configurations)" in message
    page._undo(nullable)
    assert page.changes() == 1
    view.review_changes()
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.current_tab().review, timeout=WAIT)
    patch = window.current_tab().patch.data.decode()
    assert '+    <PackageReference Include="Serilog" Version="4.1.0" />' in patch
    assert patch.count("\n+ ") == 3, "a group around it, and nothing else"
    assert "Serilog" not in (sharp / "App/App.csproj").read_text()


def test_undo_of_everything_leaves_the_file_alone(qtbot, place, sharp):  # noqa: F811
    _, view = shown(qtbot, place, sharp)
    page = view.project_page
    page.mode.setCurrentIndex(1)
    unsafe = SHARP_SETTINGS["/AllowUnsafeBlocks"]
    page.set_value(unsafe, "true")
    assert page.changes() == 1 and page.contents()
    page._undo(unsafe)
    assert page.changes() == 0 and not page.contents()


def test_changes_follow_a_project_that_changes_on_the_disk(qtbot, place, sharp):  # noqa: F811
    _, view = shown(qtbot, place, sharp)
    page = view.project_page
    page.mode.setCurrentIndex(0)
    page.set_value(SHARP_SETTINGS["/Version"], "2.0")
    path = sharp / "App/App.csproj"
    path.write_text(path.read_text().replace("<OutputType>Exe", "<OutputType>WinExe"))
    assert page.renew() == ""
    text = page.contents()["App/App.csproj"].decode()
    assert "WinExe" in text and text.count("<Version>2.0</Version>") == 1
    assert "Condition" not in text, "one value for all stays one line"


def test_packages_are_removed_and_added_with_the_mouse(qtbot, place, sharp, menus, monkeypatch):  # noqa: F811
    path = sharp / "App/App.csproj"
    path.write_text(
        path.read_text().replace("<ItemGroup>", '<ItemGroup>\n    <PackageReference Include="A" />')
    )
    _, view = shown(qtbot, place, sharp)
    view.pages.setCurrentIndex(PAGE_PROJECT)
    page = view.project_page
    page._packages.setExpanded(True)
    seen = menus("projectpage")
    page._menu(page.tree.visualItemRect(row(page, "A")).center())
    names = [action.text() for action in seen[-1].actions()]
    assert names == ["Undo change", "Remove package"]
    seen[-1].actions()[1].trigger()
    assert row(page, "A").text(1) == "Not set", "it stays in sight until the review"
    assert page.changes() == 1

    def answer(dialog):
        assert not dialog.add.isEnabled()
        dialog.name.setText("not a name")
        assert not dialog.add.isEnabled()
        dialog.name.setText("Serilog")
        return PackageDialog.DialogCode.Accepted if dialog.add.isEnabled() else None

    monkeypatch.setattr(PackageDialog, "exec", answer)
    last = page._packages.child(page._packages.childCount() - 1)
    page._clicked(last, 0)
    assert page.tree.currentItem().text(0) == "Serilog"
    assert page.current_file().packages["Serilog"] == "*", "the newest without a version"


def test_the_search_never_shows_packages_of_a_native_project(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    _, view = shown(qtbot, place, repo)
    page = view.project_page
    page.search.setText("warn")
    page.search.setText("")
    assert page._packages.isHidden() and page._more.isHidden()


# warnings


def report(fresh=1, old=3, errors=0):
    problems = [Problem("warning", f"old {i}", "C4101", "a.cpp", i + 1) for i in range(old)]
    problems += [
        Problem("warning", f"new {i}", "C4244", "b.cpp", i + 1, fresh=True) for i in range(fresh)
    ]
    problems += [Problem("error", f"bad {i}", "C2059", "c.cpp", i + 1) for i in range(errors)]
    return Report("r", "a.sln", ["Release|x64"], ok=not errors, problems=problems)


def texts(view):
    return [problem.text for problem in view.problems]


def test_new_warnings_or_all_of_them(qtbot):
    view = ProblemsView()
    qtbot.addWidget(view)
    view.resize(900, 400)
    view.show()
    picked = []
    view.only_new_picked.connect(picked.append)
    view.only_new_picked.connect(view.show_only_new)
    view.show_report(report(errors=1))
    assert texts(view) == ["bad 0", "new 0"] and view.count == 2, "errors are always there"
    assert view.new_button.text() == "New  1" and view.all_button.text() == "All  4"
    view.list.setCurrentRow(1)
    qtbot.mouseClick(view.all_button, Qt.MouseButton.LeftButton)
    assert picked == [False] and len(texts(view)) == 5
    assert view.current().text == "new 0", "the selected one stays selected"
    view.show_report(report(0, 0, 1))
    assert not view.choice.isVisible(), "without warnings there is nothing to choose"


def test_only_old_warnings(qtbot):
    view = ProblemsView()
    qtbot.addWidget(view)
    view.show()
    view.show_report(report(0))
    assert view.none.isVisible() and not view.list.isVisible() and view.count == 0
    assert not view.editor_button.isVisible() and view.choice.isVisible()
    view.show_only_new(False)
    assert view.list.isVisible() and view.count == 3


def test_a_good_build_without_warnings(qtbot):
    view = ProblemsView()
    qtbot.addWidget(view)
    view.show_report(report(0, 0))
    assert view.empty_text.text() == "No problems" and view.count == 0


def test_long_lists_are_cut(qtbot, monkeypatch):
    monkeypatch.setattr(buildview, "SHOWN", 2)
    view = ProblemsView()
    qtbot.addWidget(view)
    view.show_only_new(False)
    view.show_report(report())
    assert view.list.count() == 2 and view.count == 4, "the number tells the truth"


def test_one_choice_for_all_lists(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    patch = place.patch(repo, {"src/session.cpp": "int Run() { return 0; }\n"})
    window = opened(qtbot, place, patch)
    view, tab = window.build_view, window.current_tab()
    window.builds._reports.clear()
    view.problems.show_report(report())
    tab.problems.show_report(report())
    view.problems.all_button.click()
    assert not tab.problems.only_new and place.store.get("only_new_warnings") is False
    assert len(texts(tab.problems)) == 4


def test_new_warnings_go_to_claude(qtbot, place):  # noqa: F811
    """A build without errors can still have something to fix."""
    repo = place.repository("alpha")
    window, view = shown(qtbot, place, repo)
    good = replace(report(), root=str(repo), started=time.time())
    good.problems[-1] = replace(good.problems[-1], path=str(repo / "src/session.cpp"))
    window.builds._reports[next(iter(view._known))] = good
    view.pages.setCurrentIndex(PAGE_PROBLEMS)
    view.show_report(good)
    view._controls()
    assert view.agent_button.isVisibleTo(view.pages) or not view.agent_button.isHidden()
    from PySide6.QtWidgets import QApplication

    QApplication.clipboard().clear()
    view.copy_for_agent()
    qtbot.waitUntil(lambda: bool(QApplication.clipboard().text()), timeout=WAIT)
    text = QApplication.clipboard().text()
    assert "## Warnings" in text and "new 0" in text and "old 0" not in text
    assert "new warnings. Fix their cause" in text
    view.show_report(report(0))
    view._controls()
    assert view.agent_button.isHidden(), "old warnings are not what the patch did"
