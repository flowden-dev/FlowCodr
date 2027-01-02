"""What is built when: the steps around a patch, the list of repositories, and its pages."""

from dataclasses import replace
from pathlib import Path

import pytest
from cpp_project import fill
from PySide6.QtCore import Qt
from test_build_flow import (  # noqa: F401
    BAD,
    GOOD,
    RELEASE,
    SESSION,
    WAIT,
    built,
    choose,
    content,
    opened,
    place,
)

from flowcodr import builder, buildsetup, pythonproject
from flowcodr.buildmodel import LATER, TEST, Setup
from flowcodr.buildpage import PAGE_OUTPUT, PAGE_PROBLEMS, PAGE_PROJECT, PAGE_SETUP, Row
from flowcodr.catalog import SETTINGS
from flowcodr.components import ROLE_INFO

SHIPPING = "Shipping|x64"


def watch(window) -> list:
    seen = []
    window.builds.finished.connect(
        lambda ticket, report: seen.append((ticket.test, tuple(report.modes), report.ok))
    )
    return seen


def names(view) -> list[str]:
    rows = (view.list.item(i).data(ROLE_INFO) for i in range(view.list.count()))
    return [Path(row.root).name if isinstance(row, Row) else row.text for row in rows]


def ready(qtbot, window):
    view = window.build_view
    qtbot.waitUntil(
        lambda: window.idle() and not view._jobs and not window.builds.looking, timeout=WAIT
    )
    return view


def test_a_new_repository_is_tested_without_a_setup(qtbot, place):  # noqa: F811
    """The first patch of a repository nobody opened under Builds is compiled as well."""
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: BAD}))
    seen, tab = watch(window), window.current_tab()
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: window.idle() and bool(seen), timeout=WAIT)
    assert seen == [(True, ("Release|x64",), False)] and not tab._applied
    assert "return 4" in content(repo)


def test_the_search_for_solutions_is_waited_for(qtbot, place, monkeypatch):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: BAD}))
    ready(qtbot, window)
    window.builds._proposals.clear()
    seen, tab = watch(window), window.current_tab()
    tab.ack.setChecked(True)
    assert tab.apply() and tab.busy() and not tab._applied
    qtbot.waitUntil(lambda: window.idle() and bool(seen), timeout=WAIT)
    assert not seen[0][2] and not tab._applied


def test_without_visual_studio_nothing_stands_in_the_way(qtbot, place, monkeypatch):  # noqa: F811
    monkeypatch.setattr(builder, "installed", lambda: ())
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: BAD}))
    seen, tab = watch(window), window.current_tab()
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    assert not seen


def test_each_step_has_its_own_configuration(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: GOOD}))
    setup = replace(RELEASE, test_modes=("Debug|x64",), later_modes=("Release|x64", SHIPPING))
    window.builds.save_setup(repo, setup)
    seen, tab = watch(window), window.current_tab()
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: len(seen) == 2 and window.idle(), timeout=WAIT)
    assert seen == [
        (True, ("Debug|x64",), True),
        (False, ("Release|x64", SHIPPING), True),
    ]


@pytest.mark.parametrize("button", ["one click", "patch all"])
def test_a_quick_apply_has_its_own_steps(qtbot, place, button):  # noqa: F811
    repo = place.repository("alpha", server=True)
    window = opened(qtbot, place, place.patch(repo, {SESSION: GOOD}))
    setup = replace(RELEASE, test="on", later="on", quick_test_modes=(SHIPPING,), quick_later="off")
    window.builds.save_setup(repo, setup)
    seen, tab = watch(window), window.current_tab()
    tab.commit_panel.set_message("Change") if hasattr(tab.commit_panel, "set_message") else (
        tab.commit_panel.editor.setPlainText("Change")
    )
    if button == "one click":
        tab.ack.setChecked(True)
        assert tab.go_through()
    else:
        window._start_batch("patch", [tab])
    qtbot.waitUntil(lambda: tab._stage == "pushed" and window.idle(), timeout=WAIT)
    assert seen == [(True, (SHIPPING,), True)] and not built(repo)


def test_a_passed_test_only_counts_for_its_configurations(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place, place.patch(repo, {SESSION: GOOD}))
    window.builds.save_setup(repo, replace(RELEASE, quick_test_modes=(SHIPPING,)))
    seen, tab = watch(window), window.current_tab()
    tab.test_build()
    qtbot.waitUntil(lambda: bool(seen) and window.idle(), timeout=WAIT)
    assert not tab.wants_test()
    tab._through = True
    assert tab.wants_test()
    tab._through = False


def test_the_settings_decide_for_all_repositories(qtbot, place):  # noqa: F811
    alpha, beta = place.repository("alpha"), place.repository("beta")
    window = opened(qtbot, place)
    keeper = window.builds
    keeper.save_setup(alpha, RELEASE)
    keeper.save_setup(beta, replace(RELEASE, later="on"))
    assert keeper.wants(alpha, LATER) and keeper.wants(alpha, TEST)
    place.store.set("auto_later", "off")
    assert not keeper.wants(alpha, LATER) and keeper.wants(beta, LATER)
    assert keeper.modes_after(alpha) == () and keeper.modes_after(beta) == ("Release|x64",)
    keeper.save_setup(alpha, Setup("pyproject.toml", ("Tests|",)))
    assert not keeper.wants(alpha, TEST)
    place.store.set("auto_test", "all")
    assert keeper.wants(alpha, TEST)
    place.store.set("auto_test", "nonsense")
    assert not keeper.wants(alpha, TEST) and keeper.wants(beta, TEST)


def test_the_page_after_a_build_shows_what_matters(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.builds.save_setup(repo, RELEASE)
    window.show_builds(str(repo))
    view = ready(qtbot, window)
    view.pages.setCurrentIndex(PAGE_PROBLEMS)
    view.build()
    qtbot.waitUntil(lambda: window.idle(), timeout=WAIT)
    assert view._shown_report.ok and view.pages.currentIndex() == PAGE_OUTPUT
    (repo / SESSION).write_text(BAD)
    view.build()
    qtbot.waitUntil(lambda: window.idle(), timeout=WAIT)
    assert view.pages.currentIndex() == PAGE_PROBLEMS
    (repo / SESSION).write_text("// WARN(careful)\nint Run() { return 0; }\n")
    view.pages.setCurrentIndex(PAGE_OUTPUT)
    view.build()
    qtbot.waitUntil(lambda: window.idle(), timeout=WAIT)
    # warnings are counted on their page, and nothing is in the way of the output
    assert view._shown_report.ok and view.pages.currentIndex() == PAGE_OUTPUT
    assert view.pages.tabText(PAGE_PROBLEMS) == "Problems  1"
    # somebody who changes settings meanwhile is not interrupted
    (repo / SESSION).write_text("// TAKE_TIME(1)\nint Run() { return 0; }\n")
    view.build()
    qtbot.waitUntil(lambda: window.builds.running is not None, timeout=WAIT)
    view.pages.setCurrentIndex(PAGE_PROJECT)
    qtbot.waitUntil(lambda: window.idle(), timeout=WAIT)
    assert view.pages.currentIndex() == PAGE_PROJECT


def test_a_solution_that_cannot_be_read_says_why(qtbot, place, monkeypatch):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.builds.save_setup(repo, RELEASE)
    good = (repo / "app.sln").read_bytes()
    (repo / "app.sln").write_bytes(b"nothing")
    window.show_builds(str(repo))
    view = ready(qtbot, window)
    page = view.project_page
    assert "app.sln is not a Visual Studio solution" in view.setup_page.note.text()
    assert page.stack.currentIndex() == 1 and "app.sln" in page.empty_text.text()
    (repo / "app.sln").write_bytes(good)
    page.refresh_wanted.emit()
    ready(qtbot, window)
    assert page.stack.currentIndex() == 0 and view.setup_page.note.isHidden()

    # also something nobody thought of
    def broken(*_):
        raise RuntimeError("odd thing")

    monkeypatch.setattr(buildsetup.builder, "open_solution", broken)
    view._look_at(True)
    ready(qtbot, window)
    assert "odd thing" in view.setup_page.note.text()


def test_one_missing_fact_does_not_hide_the_others(tmp_path, monkeypatch):
    fill(tmp_path)

    def broken(*_):
        raise RuntimeError("odd thing")

    monkeypatch.setattr(buildsetup.testcopy, "leads_outside", broken)
    facts = buildsetup.look_at(tmp_path, RELEASE, buildsetup.builder.Options())
    assert facts.solution is not None and facts.outside == ""


def test_every_setting_of_a_project_can_be_edited(qtbot, place, monkeypatch):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view, page = ready(qtbot, window), window.build_view.project_page
    monkeypatch.setattr(view, "can_close", lambda: True)
    window.show_page(PAGE_PROJECT)
    values = {key: item.text(1) for key, (_, item) in page._rows.items()}
    assert values["Configuration/PlatformToolset"] == "v143"
    assert values["ClCompile/WarningLevel"] == "Level 4"
    page.search.setText("spectre")
    shown = [item for _, item in page._rows.values() if not item.isHidden()]
    assert [item.text(0) for item in shown] == ["Spectre mitigation"]
    page.search.clear()
    assert not page.tree.topLevelItem(3).isExpanded()
    # a click opens the field for a value
    setting, item = page._rows["Link/StackReserveSize"]
    item.parent().setExpanded(True)
    page.tree.scrollToItem(item)
    qtbot.wait(20)
    spot = page.tree.visualRect(page.tree.indexFromItem(item, 1))
    qtbot.mouseClick(page.tree.viewport(), Qt.MouseButton.LeftButton, pos=spot.center())
    field = page.tree.findChild(buildsetup.QLineEdit, "cell")
    field.setText("4194304")
    qtbot.keyClick(field, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: page.changes() == 1, timeout=WAIT)
    assert page.current_file().value(setting, page.mode.currentData()).text == "4194304"
    assert view.review_button.text().strip() == "Review 1 change"
    assert SETTINGS["Link/StackReserveSize"].label in page.message()


def python_repository(place, name: str) -> Path:  # noqa: F811
    repo = place.repository(name)
    (repo / "app.sln").unlink()
    (repo / "examples").mkdir()
    (repo / "pyproject.toml").write_text(f"[project]\nname = '{name}'\n")
    fill(repo / "examples")
    return repo


def test_python_repositories_have_their_own_group(qtbot, place):  # noqa: F811
    place.repository("engine")
    tool = python_repository(place, "tool")
    window = opened(qtbot, place)
    window.show_builds(str(tool))
    view = ready(qtbot, window)
    assert names(view) == ["Visual Studio", "engine", "Python", "tool"]
    assert view.main_button.text() == "Run" and view.modes.currentText() == "Syntax"
    assert not view.rebuild_button.isVisible() and not view.run_button.isVisible()
    assert not view.pages.isTabVisible(PAGE_PROJECT)
    window.show_page(PAGE_SETUP)
    page = view.setup_page
    assert page.solution_label.text() == "Project" and not page.toolset.isVisible()
    assert page.studio.currentText() == "Automatic (no .venv)"
    view.build()
    qtbot.waitUntil(lambda: window.idle(), timeout=WAIT)
    assert view._shown_report.summary == "Syntax passed"
    # the solution of the example can still be chosen
    page.solution.setCurrentText("examples/app.sln")
    page.solution.activated.emit(page.solution.currentIndex())
    ready(qtbot, window)
    assert window.builds.setup(tool).solution == "examples/app.sln"
    assert view.pages.isTabVisible(PAGE_PROJECT) and view.modes.currentText() == "Release x64"


def test_repositories_leave_the_list_and_come_back(qtbot, place):  # noqa: F811
    alpha, beta = place.repository("alpha"), place.repository("beta")
    window = opened(qtbot, place)
    window.show_builds(str(alpha))
    view = ready(qtbot, window)
    assert names(view) == ["alpha", "beta"] and view.add_row.isVisible()
    view.remove([str(alpha)])
    assert names(view) == ["beta"] and view.root == str(beta)
    assert not window.builds.tests(alpha) and view._left_out() == [str(alpha)]
    view.status.action.click()
    assert names(view) == ["alpha", "beta"] and view.root == str(alpha)
    qtbot.keyClick(view.list, Qt.Key.Key_Delete)
    assert names(view) == ["beta"]
    view._add(str(alpha))
    assert names(view) == ["alpha", "beta"] and window.builds.tests(alpha)


def test_a_patch_for_python_can_be_tested(qtbot, place):  # noqa: F811
    tool = python_repository(place, "tool")
    from conftest import run

    (tool / "core.py").write_text("X = 1\n")
    run(tool, "add", ".")
    run(tool, "commit", "-qm", "python")
    window = opened(qtbot, place, place.patch(tool, {"core.py": "X = (\n"}))
    seen, tab = watch(window), window.current_tab()
    qtbot.waitUntil(lambda: tab.test_button.isVisible(), timeout=WAIT)
    assert not tab.wants_test()
    place.store.set("auto_test", "all")
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: bool(seen) and window.idle(), timeout=WAIT)
    assert seen == [(True, ("Syntax|",), False)] and not tab._applied
    assert tab.status_label.text() == "Syntax failed: 1 error"
    assert pythonproject.is_python(tab.failed_test().solution)


def test_waiting_builds_become_one(qtbot, place, monkeypatch):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.builds.save_setup(repo, RELEASE)
    seen = watch(window)
    usual = window.may_build
    monkeypatch.setattr(window, "may_build", lambda ticket: False)
    window.builds.start(repo)
    window.builds.start(repo, modes=(SHIPPING,))
    window.builds.start(repo, action="Rebuild")
    assert [t.order.modes for t in window.builds.waiting] == [
        ("Release|x64", SHIPPING),
        ("Release|x64",),
    ]
    monkeypatch.setattr(window, "may_build", usual)
    window.builds.resume()
    qtbot.waitUntil(lambda: len(seen) == 2 and window.idle(), timeout=WAIT)
    assert all(ok for *_, ok in seen)
