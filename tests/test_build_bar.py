"""The bar and the menus of the builds, and builds that are older than their files."""

import os
import time
from pathlib import Path

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QMenu
from test_build_flow import BAD, RELEASE, SESSION, WAIT, built, opened, place, roots  # noqa: F401

from flowcodr.buildpage import PAGE_OUTPUT, PAGE_PROBLEMS, PAGE_SETUP
from flowcodr.commits import head_of, page_of, written_since
from flowcodr.components import ROLE_INFO
from flowcodr.repolist import RepoDelegate

LEFT = Qt.MouseButton.LeftButton
CTRL = Qt.KeyboardModifier.ControlModifier


def ready(qtbot, window):
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs, timeout=WAIT)
    return view


def row_of(view, root):
    rows = [view.list.item(i).data(ROLE_INFO) for i in range(view.list.count())]
    return next(row for row in rows if getattr(row, "root", "") == str(root))


def words(view, root):
    return " ".join(text for text, _ in row_of(view, root).words)


def spot(view, root) -> QPoint:
    at = roots(view).index(str(root))
    return view.list.visualItemRect(view.list.item(at)).topLeft() + QPoint(60, 12)


def entries(view, roots_):
    menu = QMenu()
    view._fill_repo_menu(menu, [str(root) for root in roots_])
    found = {action.text().split("\t")[0]: action for action in menu.actions() if action.text()}
    # the actions live as long as their menu
    found[""] = menu
    return found


def later(path: Path, seconds: int = 5):
    """As if somebody saved the file after the build."""
    moment = time.time() + seconds
    os.utime(path, (moment, moment))


def with_server(repo: Path, folder: Path) -> Path:
    """Gives the repository a server, and returns the copy of a colleague."""
    server, mate = folder / f"{repo.name}.git", folder / f"{repo.name}-mate"
    run(folder, "clone", "-q", "--bare", str(repo), str(server))
    run(repo, "remote", "add", "origin", str(server))
    run(repo, "fetch", "-q")
    branch = run(repo, "branch", "--show-current").decode().strip()
    run(repo, "branch", "-q", f"--set-upstream-to=origin/{branch}")
    run(folder, "clone", "-q", str(server), str(mate))
    for key, value in (("user.name", "Mate"), ("user.email", "mate@example.invalid")):
        run(mate, "config", key, value)
    return mate


def team_pushes(mate: Path, text: str = "int Run() { return 9; }\n"):
    (mate / SESSION).write_text(text)
    run(mate, "commit", "-qam", "Teamwork")
    run(mate, "push", "-q")


def test_a_build_gets_outdated(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = ready(qtbot, window)
    view.build()
    view = ready(qtbot, window)
    assert words(view, repo) == "Release x64 now" and not view.figures["outdated"].number
    assert window.builds.report(repo).head == head_of(repo)
    # a text changes no program
    (repo / "README.md").write_text("hello")
    later(repo / "README.md")
    view.came_back()
    ready(qtbot, window)
    assert not window.builds.outdated(repo)
    (repo / SESSION).write_text("int Run() { return 7; }\n")
    later(repo / SESSION)
    view.came_back()
    ready(qtbot, window)
    assert window.builds.outdated(repo) and words(view, repo) == "Outdated Release x64 now"
    assert view.figures["outdated"].number == 1 and "1 file is newer" in view.tip(
        row_of(view, repo)
    )
    # after a commit the file still is newer
    run(repo, "commit", "-qam", "seven")
    view.came_back()
    ready(qtbot, window)
    assert window.builds.outdated(repo)
    os.utime(repo / SESSION)
    view.build()
    ready(qtbot, window)
    assert not window.builds.outdated(repo) and not view.figures["outdated"].isEnabled()


def test_a_commit_of_built_files_is_not_newer(engine, cpp_repo):
    built_head, now = head_of(cpp_repo), time.time() + 5
    (cpp_repo / "app/main.cpp").write_text("int main() { return 2; }\n")
    run(cpp_repo, "commit", "-qam", "built before the commit")
    assert head_of(cpp_repo) != built_head
    everything = lambda paths: True  # noqa: E731
    assert written_since(engine, cpp_repo, built_head, now, everything) == 0
    later(cpp_repo / "app/main.cpp", 60)
    assert written_since(engine, cpp_repo, built_head, now, everything) == 1
    assert written_since(engine, cpp_repo, "f" * 40, now, everything) == 1
    # reports of earlier versions do not know their commit
    assert written_since(engine, cpp_repo, "", now, everything) == 0
    assert written_since(engine, cpp_repo, "", 5.0, everything) == 1


def test_several_at_once(qtbot, place):  # noqa: F811
    alpha, beta, gamma = (place.repository(name) for name in ("alpha", "beta", "gamma"))
    (beta / SESSION).write_text(BAD)
    window = opened(qtbot, place)
    window.show_builds(str(alpha))
    view = ready(qtbot, window)
    qtbot.mouseClick(view.list.viewport(), LEFT, CTRL, spot(view, beta))
    assert view.chosen() == [str(alpha), str(beta)] and view.main_button.count == 2
    assert not view.modes_field.isVisible() and not view.studio_button.isVisible()
    qtbot.mouseClick(view.main_button, LEFT)
    ready(qtbot, window)
    assert built(alpha) and not built(gamma)
    assert view.figures["failed"].number == 1 and "1 error" in words(view, beta)
    # with several the result has a name
    assert view.status.label.text().startswith("beta: Build failed")
    assert view.pages.currentIndex() == PAGE_PROBLEMS
    qtbot.mouseClick(view.list.viewport(), LEFT, pos=spot(view, alpha))
    assert view.status.label.text().startswith("Build succeeded")
    assert view.pages.currentIndex() == PAGE_OUTPUT


def test_a_number_chooses_what_it_counts(qtbot, place):  # noqa: F811
    alpha, beta = place.repository("alpha"), place.repository("beta")
    (beta / SESSION).write_text(BAD)
    window = opened(qtbot, place)
    window.show_builds(str(alpha))
    view = ready(qtbot, window)
    view.build_all([str(alpha), str(beta)])
    ready(qtbot, window)
    qtbot.mouseClick(view.figures["failed"], LEFT)
    assert view.chosen() == [str(beta)] and view.root == str(beta)
    assert view.list.item(0).isHidden() and not view.list.item(1).isHidden()
    (beta / SESSION).write_text("int Run() { return 1; }\n")
    view.build()
    ready(qtbot, window)
    # it works again, so there is nothing left to show and the whole list is back
    assert view._figure == "" and not view.list.item(0).isHidden()
    assert view.chosen() == [str(beta)]


def test_the_menu_of_a_repository(qtbot, place, monkeypatch):  # noqa: F811
    alpha, beta = place.repository("alpha"), place.repository("beta")
    window = opened(qtbot, place)
    window.show_builds(str(alpha))
    view = ready(qtbot, window)
    found = entries(view, [alpha])
    assert list(found)[:5] == [
        "Build Release x64",
        "Build only",
        "Rebuild",
        "Clean",
        "Pull and build",
    ]
    assert {"Open folder", "Open terminal", "Open in Visual Studio", "Copy path"} <= found.keys()
    assert not found["Start the program"].isEnabled()
    only = {action.text(): action for action in found["Build only"].menu().actions()}
    only["Debug x64"].trigger()
    ready(qtbot, window)
    assert (alpha / "build/Debug/app.exe").is_file() and not built(alpha)
    started = []
    monkeypatch.setattr("flowcodr.buildpage.open_with_system", started.append)
    found = entries(view, [alpha])
    program = next(text for text in found if text.startswith("Start "))
    assert program.endswith(".exe") and found[program].isEnabled()
    found[program].trigger()
    qtbot.waitUntil(lambda: bool(started), timeout=WAIT)
    assert started[0].is_file() and started[0].suffix == ".exe"
    several = entries(view, [alpha, beta])
    assert "Build only" not in several and "Open folder" not in several
    several["Rebuild"].trigger()
    ready(qtbot, window)
    assert built(alpha) and built(beta)
    found = entries(view, [beta])
    found["Show in Repositories"].trigger()
    assert window.shows_repos() and window.repo_view.chosen == [str(beta)]


def test_build_from_the_repositories(qtbot, place):  # noqa: F811
    alpha, beta = place.repository("alpha"), place.repository("beta")
    window = opened(qtbot, place)
    window.show_repos()
    window.builds.look([str(alpha), str(beta)])
    qtbot.waitUntil(lambda: window.idle() and window.builds.shown(beta), timeout=WAIT)
    repositories = window.repo_view
    # nothing is chosen, so nothing is built
    window.build()
    ready(qtbot, window)
    assert window.shows_builds() and not built(alpha) and not built(beta)
    window.show_repo(str(beta))
    qtbot.wait(100)
    assert repositories.build_button.isVisible()
    assert repositories.build_button.toolTip().startswith("Build Release x64")
    qtbot.mouseClick(repositories.build_button, LEFT)
    assert window.shows_builds() and window.build_view.root == str(beta)
    ready(qtbot, window)
    assert built(beta) and not built(alpha)
    (beta / "build/Release/app.exe").unlink()
    window.show_repos()
    window.build("Rebuild")
    ready(qtbot, window)
    assert built(beta) and not built(alpha)


def test_the_button_in_a_row(qtbot, place):  # noqa: F811
    alpha, beta = place.repository("alpha"), place.repository("beta")
    window = opened(qtbot, place)
    window.show_builds(str(alpha))
    view = ready(qtbot, window)
    rect = view.list.visualItemRect(view.list.item(1))
    pill = RepoDelegate.pill(rect, row_of(view, beta))
    qtbot.mouseClick(view.list.viewport(), LEFT, pos=pill.center())
    assert view.root == str(alpha) and view.chosen() == [str(alpha)]
    assert not row_of(view, beta).ready
    ready(qtbot, window)
    assert built(beta) and not built(alpha)


def test_new_commits_before_a_build(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    mate = with_server(repo, place.folder)
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = ready(qtbot, window)
    assert not view.pull_button.isVisible()
    team_pushes(mate)
    window.repos.check([str(repo)], asked=True)
    ready(qtbot, window)
    assert words(view, repo).startswith("1 behind") and view.figures["updates"].number == 1
    assert view.pull_button.isVisible() and view.pull_button.count == 1
    qtbot.mouseClick(view.pull_button, LEFT)
    assert not view.main_button.isEnabled() and "Pulling" in words(view, repo)
    ready(qtbot, window)
    assert "return 9" in (repo / SESSION).read_text() and built(repo)
    assert "Build succeeded" in view.status.label.text() and not view.figures["updates"].number
    # from now on before every build
    window.show_page(PAGE_SETUP)
    view.setup_page.pull.click()
    assert window.builds.setup(repo).pull
    ready(qtbot, window)
    team_pushes(mate, "int Run() { return 10; }\n")
    view.build()
    ready(qtbot, window)
    assert "return 10" in (repo / SESSION).read_text() and not window.builds.outdated(repo)


def test_nothing_old_is_built_by_mistake(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    mate = with_server(repo, place.folder)
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = ready(qtbot, window)
    team_pushes(mate)
    (place.folder / "alpha.git").rename(place.folder / "away.git")
    view.pull_and_build()
    ready(qtbot, window)
    assert view.status.label.text() == "alpha not pulled, not built" and not built(repo)
    assert view.status.tone == "error" and view.status.label.toolTip()
    view.status.action.click()
    ready(qtbot, window)
    assert built(repo)


def test_a_repository_without_a_server_is_built_anyway(qtbot, place):  # noqa: F811
    repo = place.repository("alpha")
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = ready(qtbot, window)
    view.pull_and_build()
    ready(qtbot, window)
    assert built(repo) and "Build succeeded" in view.status.label.text()


def test_a_stopped_pull_builds_nothing(qtbot, place, monkeypatch):  # noqa: F811
    repo = place.repository("alpha")
    mate = with_server(repo, place.folder)
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = ready(qtbot, window)
    team_pushes(mate)
    monkeypatch.setattr(window, "patches_running", lambda root: True)
    view.pull_and_build()
    assert window.repos.pulling(repo) == "waiting" and not view.main_button.isEnabled()
    window.repos.cancel_waiting()
    ready(qtbot, window)
    assert not built(repo) and view.main_button.isEnabled() and not view.status.working


def test_places(tmp_path, repo, monkeypatch):
    from flowcodr import desktop

    assert page_of(repo) == ""
    for url, page in (
        ("https://github.com/flowden-dev/FlowCodr.git", "https://github.com/flowden-dev/FlowCodr"),
        ("git@github.com:a/b.git", "https://github.com/a/b"),
        ("https://gitlab.com/a/b/c", "https://gitlab.com/a/b/c"),
        ("https://example.org/a/b", ""),
    ):
        run(repo, "config", "remote.origin.url", url)
        assert page_of(repo) == page
    started = []
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda *a, **k: started.append((a, k)))
    monkeypatch.setattr(desktop.shutil, "which", lambda name: f"/bin/{name}")
    desktop.open_terminal(repo)
    assert started[0][1]["cwd"] == str(repo)
    with pytest.raises(FileNotFoundError):
        desktop.open_with_system(tmp_path / "gone.exe")
    monkeypatch.setattr(desktop.shutil, "which", lambda name: None)
    with pytest.raises(FileNotFoundError):
        desktop.open_terminal(repo)
