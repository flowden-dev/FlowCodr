"""Closing a patch leads back to where it was opened from, and closes FlowCodr only when the
patch opened it."""

import pytest
from conftest import run
from PySide6.QtCore import Qt
from test_patch_all import answer, hook  # noqa: F401
from test_repository_view import start, teams  # noqa: F401
from test_update_flow import text

LEFT = Qt.MouseButton.LeftButton
WAIT = 20000


@pytest.fixture
def patches(tmp_path, teams):  # noqa: F811
    """Three patches for three repositories."""
    found = []
    for team in teams:
        name = team.repo.name
        # otherwise the patch would fit all three
        (team.repo / "main.txt").write_text(text({4: name}))
        run(team.repo, "commit", "-qam", "Name")
        run(team.repo, "push", "-q")
        path = tmp_path / f"{name}.patch"
        path.write_bytes(team.patch({3: "new", 4: name}))
        found.append(path)
    return found


def opened(qtbot, window, *paths):
    count = window.tab_count() + len(paths)
    window.open_paths([str(path) for path in paths])
    qtbot.waitUntil(lambda: window.tab_count() == count and window.idle(), timeout=WAIT)
    return window.current_tab()


def applied(qtbot, window, tab):
    """Applied, and committed in another program."""
    window.set_commits_elsewhere([tab.target()], True)
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=WAIT)
    assert tab.finish_button.isVisible()
    return tab.finish_button


def test_a_patch_that_opened_the_window_closes_it(qtbot, start, teams, patches):  # noqa: F811
    window = start(teams, patches[0])
    # a look at another view changes nothing
    window.show_repos()
    window.show_patches()
    button = applied(qtbot, window, window.current_tab())
    assert button.text().strip() == "Close" and "Close FlowCodr" in button.toolTip()
    qtbot.mouseClick(button, LEFT)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=WAIT)


def test_a_patch_in_an_open_window_leads_back(qtbot, start, teams, patches):  # noqa: F811
    window = start(teams)
    assert window.shows_repos()
    tab = opened(qtbot, window, patches[0])
    button = applied(qtbot, window, tab)
    assert button.text().strip() == "Back" and "the repositories" in button.toolTip()
    qtbot.mouseClick(button, LEFT)
    assert window.shows_repos() and window.isVisible() and not window.tab_count()
    # without a patch the key closes the window
    window.finish()
    assert not window.isVisible()


def test_only_the_last_of_several_leads_back(qtbot, start, teams, patches):  # noqa: F811
    window = start(teams)
    window.show_builds()
    opened(qtbot, window, *patches[:2])
    first, second = window.tabs()
    window.select_tab(first)
    button = applied(qtbot, window, first)
    assert button.text().strip() == "Close" and "this patch" in button.toolTip()
    qtbot.mouseClick(button, LEFT)
    assert window.current_tab() is second and window.shows_patches()
    button = applied(qtbot, window, second)
    assert button.text().strip() == "Back" and "the builds" in button.toolTip()
    qtbot.mouseClick(button, LEFT)
    assert window.shows_builds() and window.isVisible()


def named(window):
    for tab in window.tabs():
        tab.commit_panel.editor.setPlainText("Change a line")


def test_a_tab_that_closes_by_itself_leads_back(
    qtbot,
    start,  # noqa: F811
    teams,  # noqa: F811
    patches,
    answer,  # noqa: F811
):
    window = start(teams)
    window.set_option("close_after_apply", True)
    opened(qtbot, window, patches[0])
    named(window)
    answer()
    window.patch_one()
    qtbot.waitUntil(lambda: not window.tab_count() and window.idle(), timeout=WAIT)
    qtbot.wait(100)
    assert window.isVisible() and window.shows_repos()
    assert teams[0].subjects()[0] == "Change a line"


def test_patch_all_in_an_open_window(qtbot, start, teams, patches, answer):  # noqa: F811
    window = start(teams)
    opened(qtbot, window, *patches)
    named(window)
    answer()
    window.patch_all()
    qtbot.waitUntil(lambda: window.overview and window.overview.over, timeout=WAIT)
    qtbot.wait(200)
    view = window.overview
    # nothing counts down, because the window was open before
    assert window.isVisible() and view is not None and not view.counting
    assert view.close_button.text().strip() == "Back"
    qtbot.mouseClick(view.close_button, LEFT)
    assert window.shows_repos() and window.isVisible() and window.overview is None


def test_a_patch_from_the_overview_leads_back_to_it(
    qtbot,
    start,  # noqa: F811
    teams,  # noqa: F811
    patches,
    answer,  # noqa: F811
):
    window = start(teams, patches[0], patches[1])
    named(window)
    hook(teams[1].repo, "pre-commit", "exit 1")
    answer()
    window.patch_all()
    view = window.overview
    qtbot.waitUntil(lambda: view.over and window.idle(), timeout=WAIT)
    tab = window.tabs()[0]
    entry = next(e for e in view.entries if e.tab is tab)
    entry.row.button.click()
    assert window.current_tab() is tab and tab.back_button.isVisible()
    assert "Patch all" in tab.back_button.toolTip()
    window.close_tab(tab)
    assert window.overview_in_front() and window.isVisible()
