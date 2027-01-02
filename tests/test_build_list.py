"""The list of the builds view: groups, numbers, menus, taking something off the list and bringing it
back, and what the view says when something is not possible."""

from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication
from test_build_flow import (  # noqa: F401
    BAD,
    GOOD,
    RELEASE,
    SESSION,
    WAIT,
    built,
    opened,
    place,
)

from flowcodr.buildmodel import NO_PROJECT, TRY, Order, State
from flowcodr.buildpage import (
    PAGE_OUTPUT,
    PAGE_PROBLEMS,
    PAGE_PROJECT,
    PAGE_SETUP,
    progress_words,
    state_words,
    ticket_words,
)
from flowcodr.builds import Ticket
from flowcodr.projects import Scope
from flowcodr.repolist import Section
from flowcodr.vcxproj import SETTINGS


@pytest.fixture
def shown(qtbot, place):  # noqa: F811
    """The builds view with two repositories, the first one in a project."""
    alpha, beta = place.repository("alpha"), place.repository("beta")
    window = opened(qtbot, place)
    for root in (alpha, beta):
        window.builds.save_setup(root, RELEASE)
    window.projects.create("Harbor", roots=[str(alpha)])
    window.show_builds(str(alpha))
    view = window.build_view
    window.alpha, window.beta = alpha, beta
    calm(qtbot, window)
    assert view.root == str(alpha)
    return window


def calm(qtbot, window):
    qtbot.waitUntil(
        lambda: window.idle() and not window.build_view._jobs and window.builds.settled,
        timeout=WAIT,
    )


def heads(view) -> list[str]:
    return [row.text for row in view.list.listed() if isinstance(row, Section)]


def texts(menu) -> list[str]:
    return [action.text().split("\t")[0] for action in menu.actions() if action.text()]


def entry(menu, text):
    return next(a for a in menu.actions() if a.text().split("\t")[0].startswith(text))


def wait_for_build(qtbot, window, root):
    qtbot.waitUntil(lambda: window.builds.report(root) is not None, timeout=WAIT)
    calm(qtbot, window)


# the list


def test_groups_follow_the_choice(qtbot, shown):
    view = shown.build_view
    sidebar = view.sidebar
    shown.projects.set_favorite([str(shown.beta)], True)
    for group, titles in (
        ("project", ["Favorites", "Harbor"]),
        ("none", ["Favorites", "Others"]),
        ("kind", ["Favorites", "Visual Studio"]),
    ):
        sidebar.group = group
        view._fill_list()
        assert heads(view) == titles, group
    assert view.sections() == ["favorites", "kind:studio"]


def test_a_section_has_its_own_menu(qtbot, shown, menus):
    view = shown.build_view
    view.sidebar.group = "project"
    view._fill_list()
    found = menus("buildpage", "scopes")
    key = next(key for key in view.sections() if key.startswith("project:"))
    view.root = str(shown.beta)
    view._section_menu(key, QPoint(0, 0))
    assert texts(found[0]) == ["Build 1 repository", "Pull and build", "Choose all", "Edit project"]
    entry(found[0], "Choose all").trigger()
    assert view.chosen() == [str(shown.alpha)] == [view.root]
    entry(found[0], "Build 1").trigger()
    wait_for_build(qtbot, shown, shown.alpha)
    assert built(shown.alpha) and not built(shown.beta)


def test_search_figure_and_scope_end_one_after_the_other(qtbot, shown):
    view = shown.build_view
    (shown.alpha / SESSION).write_text(BAD)
    view.build()
    wait_for_build(qtbot, shown, shown.alpha)
    shown.projects.show(Scope(projects=frozenset((1,))))
    view._filter_list(next(name for name, figure in view.figures.items() if figure.number))
    view.sidebar.search.setText("alp")
    qtbot.waitUntil(lambda: bool(view.sidebar.words))
    assert view.end_filter() and not view.sidebar.search.text()
    assert view.end_filter() and not view._figure
    assert view.end_filter() and not shown.projects.scope
    assert not view.end_filter() and len(view.list.roots()) == 2


def test_nothing_fits_the_filter(qtbot, shown):
    view = shown.build_view
    view.sidebar.search.setText("no such name")
    qtbot.waitUntil(lambda: view.list.roots() == [])
    assert view.root == "" and view.main.currentIndex() == 1
    assert not view._can_stop(view.chosen())
    view.sidebar.search.clear()
    qtbot.waitUntil(lambda: bool(view.root))
    assert view.main.currentIndex() == 0


def test_off_the_list_and_back(qtbot, shown, menus):
    view = shown.build_view
    found = menus("buildpage")
    view.list.select([str(shown.alpha), str(shown.beta)], str(shown.alpha))
    view.remove_chosen()
    assert view.stack.currentIndex() == 1 and "2 repositories removed" in view.status.label.text()
    view.status.action.click()
    calm(qtbot, shown)
    assert len(view.list.roots()) == 2 and shown.builds.setup(shown.alpha) == RELEASE
    view.remove([str(shown.beta)])
    assert view.list.roots() == [str(shown.alpha)]
    # the last row offers what is left out
    view._show_more()
    assert texts(found[-1]) == ["beta", "Another folder"]
    found[-1].actions()[0].trigger()
    calm(qtbot, shown)
    assert view.root == str(shown.beta) and not shown.builds.setup(shown.beta).hidden


def test_another_folder(qtbot, shown, menus):
    view = shown.build_view
    found, asked = menus("buildpage"), []
    view.add_requested.disconnect()
    view.add_requested.connect(lambda: asked.append(1))
    view._show_more()
    assert asked == [1] and found == [], "with nothing left out it is the only choice"


def test_a_repository_without_a_solution_gets_commands(qtbot, shown, place):  # noqa: F811
    """Anything can be built with a command of its own."""
    view = shown.build_view
    plain = place.folder / "plain"
    plain.mkdir()
    (plain / "notes.txt").write_text("x")
    view._add(str(plain))
    calm(qtbot, shown)
    assert shown.builds.setup(plain).solution == NO_PROJECT
    assert view.pages.currentIndex() == PAGE_SETUP


def test_a_solution_in_an_example_is_added_by_hand(qtbot, shown, place):  # noqa: F811
    from cpp_project import fill

    view = shown.build_view
    other = place.folder / "other"
    fill(other / "deep")
    view._add(str(other))
    calm(qtbot, shown)
    assert shown.builds.setup(other).solution == "deep/app.sln"


# the menu of a repository


def test_only_one_configuration(qtbot, shown, menus):
    view = shown.build_view
    found = menus("buildpage", "repomenu", "scopes")
    row = view.list.visualItemRect(view.list.item(view.list.currentRow()))
    view._repo_menu(row.center())
    view._repo_menu(QPoint(10, 5000))
    (menu,) = found
    only = entry(menu, "Build only")
    modes = only.menu()
    next(a for a in modes.actions() if a.text() == "Debug x64").trigger()
    wait_for_build(qtbot, shown, shown.alpha)
    assert (shown.alpha / "build/Debug/app.exe").is_file() and not built(shown.alpha)
    assert shown.builds.setup(shown.alpha) == RELEASE, "the setup stays"


def test_actions_while_a_build_runs(qtbot, shown, menus):
    view = shown.build_view
    found = menus("buildpage", "repomenu", "scopes")
    view.build()
    from PySide6.QtWidgets import QMenu

    menu = QMenu()
    qtbot.addWidget(menu)
    view._fill_repo_menu(menu, [str(shown.alpha)])
    assert entry(menu, "Stop").isEnabled() and not entry(menu, "Build").isEnabled()
    assert not entry(menu, "Remove from").isEnabled()
    view.remove([str(shown.alpha)])
    assert str(shown.alpha) in view.list.roots(), "nothing disappears while it is built"
    entry(menu, "Stop").trigger()
    calm(qtbot, shown)
    assert found == [] and not built(shown.alpha)


# actions of the bar


def test_the_build_key_reviews_changed_settings(qtbot, shown):
    """On the page of a project the key does what the button says."""
    view = shown.build_view
    view.pages.setCurrentIndex(PAGE_PROJECT)
    view.project_page.set_value(SETTINGS["ClCompile/WarningLevel"], "Level1")
    view.primary()
    qtbot.waitUntil(lambda: shown.tab_count() == 1, timeout=WAIT)
    calm(qtbot, shown)
    assert shown.current_tab().patch.files[0].path == "app/app.vcxproj" and not built(shown.alpha)


def test_changes_that_are_gone_open_no_patch(qtbot, shown):
    view = shown.build_view
    view.review_changes()
    assert view.status.label.text() == "No change left" and shown.tab_count() == 0
    view.project_page.set_value(SETTINGS["ClCompile/WarningLevel"], "Level1")
    (shown.alpha / "app/app.vcxproj").unlink()
    view.review_changes()
    assert view.status.tone == "error" and "app.vcxproj" in view.status.label.toolTip()
    view.project_page.discard()


def test_rebuild_and_a_missing_configuration(qtbot, shown):
    view = shown.build_view
    view.rebuild()
    wait_for_build(qtbot, shown, shown.alpha)
    assert shown.builds.report(shown.alpha).action == "Rebuild"
    shown.builds.save_setup(shown.alpha, replace(RELEASE, modes=()))
    shown.builds._proposals.clear()
    view.build()
    assert view.status.label.text() == "No configuration chosen"
    assert view.pages.currentIndex() == PAGE_SETUP


def test_without_git_nothing_old_is_built(qtbot, shown, monkeypatch):
    view = shown.build_view
    monkeypatch.setattr(shown, "engine", None)
    view.pull_and_build()
    assert view.status.label.text() == "Git not found, not built" and not view._pull_first
    assert shown.builds.ticket(shown.alpha) is None


def test_the_program_and_the_log(qtbot, shown, monkeypatch):
    view = shown.build_view
    revealed, opened_files = [], []
    monkeypatch.setattr("flowcodr.desktop.reveal", revealed.append)
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened_files.append(url))
    view._reveal()
    view._open_log()
    assert revealed == opened_files == []
    view.build()
    wait_for_build(qtbot, shown, shown.alpha)
    view._fill_menu()
    for text in ("Open the full log", "Copy the output"):
        assert entry(view.menu, text).isEnabled()
        entry(view.menu, text).trigger()
    assert Path(opened_files[0].toLocalFile()).is_file()
    assert "Release" in QApplication.clipboard().text()
    view._reveal()
    assert revealed == [Path(shown.builds.report(shown.alpha).outputs[-1])]
    # an earlier build is shown again from the same menu
    (shown.alpha / SESSION).write_text(BAD)
    view.build()
    qtbot.waitUntil(lambda: not shown.builds.report(shown.alpha).ok, timeout=WAIT)
    calm(qtbot, shown)
    assert view.pages.currentIndex() == PAGE_PROBLEMS
    view._fill_menu()
    good = next(a for a in view.menu.actions() if "succeeded" in a.text())
    good.trigger()
    assert view.pages.currentIndex() == PAGE_OUTPUT and view._shown_report.ok
    (shown.alpha / SESSION).write_text(GOOD)


def test_focus_goes_to_the_search_of_the_page(qtbot, shown):
    view = shown.build_view
    shown.activateWindow()
    view.pages.setCurrentIndex(PAGE_PROJECT)
    view.focus_find()
    assert view.project_page.search.hasFocus() or not shown.isActiveWindow()
    view.focus_beside()


def test_news_are_asked_for_by_hand(qtbot, shown, monkeypatch):
    view = shown.build_view
    asked = []
    monkeypatch.setattr(
        shown.repos, "check", lambda roots, asked_=False, **k: asked.append((roots, k))
    )
    view.check_again()
    assert asked == [([str(shown.alpha)], {"asked": True})]
    assert view.status.label.text() == "Checking for updates"


@pytest.mark.parametrize(
    ("state", "words"),
    [
        (State("Running", file="a.py", quiet=180), "a.py, no output for 3 min"),
        (State("Compiling", compiled=1), "1 file"),
        (State("Compiling", compiled=7, quiet=20), "7 files"),
    ],
)
def test_what_a_running_build_says(state, words):
    assert progress_words(state) == words


def test_the_step_of_a_running_build():
    assert state_words(State("Building", "Release x64", 2, 3)) == "Building Release x64 (2 of 3)"
    assert state_words(State("Waiting", "Release x64", 0, 3)) == "Waiting"


def test_what_a_build_is_for():
    def words(order, test=True):
        return ticket_words(Ticket("/a", test, order=order, state=State("Building", "Release")))

    order = Order(Path("/a"), Path("/a/a.sln"), (), RELEASE)
    assert words(None, False) == "Building Release" and words(None) == "Test: Building Release"
    assert words(replace(order, action=TRY)) == "Try: Building Release"
    assert words(replace(order, commit="a" * 40)) == "Investigator: Building Release"


def test_a_favorite_says_what_builds_it(qtbot, shown):
    view, projects = shown.build_view, shown.projects

    def signs() -> dict[str, tuple]:
        rows = [row for row in view.list.listed() if not isinstance(row, Section)]
        return {row.name: row.sign for row in rows}

    assert set(signs().values()) == {()}, "the sections have the names of the tools already"
    projects.set_favorite([str(shown.alpha)], True)
    assert signs() == {"alpha": ("studio", "violet"), "beta": ()}
    # one row that is renewed by itself keeps it
    view._update_row(str(shown.alpha))
    assert signs()["alpha"] == ("studio", "violet")
    delegate = view.list.itemDelegate()
    row = next(row for row in view.list.listed() if getattr(row, "name", "") == "alpha")
    area = view.list.rect()
    sign, tile = delegate.sign(area), delegate.tile(area, row)
    assert sign.size() == tile.size() and sign.right() < tile.left()
    assert delegate.left(row) - delegate.left() == tile.left() - sign.left()
    assert not view.list.grab().isNull()
    # only the favorites, in sections by tool: nothing has to be said twice
    projects.show(Scope(favorites=True))
    assert signs() == {"alpha": ()}
    view.sidebar.choose_group("none")
    assert signs() == {"alpha": ("studio", "violet")}


def test_the_buttons_of_the_list_are_in_order(shown):
    header = shown.build_view.panel_header
    names = [
        header._row.itemAt(i).widget().accessibleName() or header._row.itemAt(i).widget().toolTip()
        for i in range(header._row.count())
    ]
    assert names == ["Search repositories", "Only favorites", "Filter by project", "List"]
