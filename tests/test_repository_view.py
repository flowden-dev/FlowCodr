import shutil
import time
from datetime import date
from pathlib import Path
from subprocess import CalledProcessError

import pytest
from conftest import run
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu
from test_leaks import GITHUB
from test_update_flow import Team, text

from flowcodr.commits import WORK, Commit
from flowcodr.commitview import Head, initials, with_heads
from flowcodr.components import ROLE_INFO
from flowcodr.days import ago, day_date, day_name, full_date
from flowcodr.repolist import RepoDelegate, Row, Section
from flowcodr.repopage import PAGE_CHANGES, PAGE_COMMITS
from flowcodr.storage import Store
from flowcodr.window import MainWindow

LEFT = Qt.MouseButton.LeftButton
WAIT = 20000


@pytest.fixture
def teams(tmp_path):
    found = []
    for name in ("alpha", "beta", "gamma"):
        team = Team(tmp_path, name)
        run(team.mate, "config", "user.name", f"Mate {name.title()}")
        run(team.mate, "config", "user.email", f"{name}@example.invalid")
        found.append(team)
    return found


@pytest.fixture
def start(qtbot, tmp_path):
    """Opens the tool, as a double click on its icon does."""

    def opened(repos, *patches, store=None):
        store = store or Store(tmp_path / "settings")
        for repo in repos:
            store.remember(getattr(repo, "repo", repo))
        window = MainWindow(store, [str(path) for path in patches])
        qtbot.addWidget(window)
        window.resize(1400, 800)
        window.show()
        settled(qtbot, window)
        return window

    return opened


def settled(qtbot, window):
    qtbot.waitUntil(lambda: window._git_searched and window.idle(), timeout=WAIT)
    qtbot.wait(150)
    view = window.repo_view
    if view is not None:
        qtbot.waitUntil(lambda: view.detail._job is None and not view._later.isActive())


def label(button):
    return f"{button.text()} {button.count}" if button.count else button.text()


def numbers(view):
    return {name: figure.number for name, figure in view.figures.items()}


def rows(view):
    return {row.name: row for row in view._rows()}


def words(view, name):
    return " ".join(text for text, _ in rows(view)[name].words)


def listed(view):
    items = [view.list.item(i).data(Qt.ItemDataRole.UserRole + 1) for i in range(view.list.count())]
    return [row.text if isinstance(row, Section) else row.name for row in items]


def subjects(view):
    return [row.subject for row in view.commits.rows() if isinstance(row, Commit)]


def item_of(view, name):
    return next(
        view.list.item(i)
        for i in range(view.list.count())
        if getattr(view.list.item(i).data(Qt.ItemDataRole.UserRole + 1), "name", "") == name
    )


def click(qtbot, view, name, keys=Qt.KeyboardModifier.NoModifier):
    place = view.list.visualItemRect(item_of(view, name)).topLeft() + QPoint(60, 12)
    qtbot.mouseClick(view.list.viewport(), LEFT, keys, place)


# starting


def test_without_a_patch_the_repositories_open(qtbot, start, teams):
    window = start(teams)
    assert window.shows_repos() and window.repos_button.isChecked()
    assert window.windowTitle() == "Repositories - FlowCodr"
    assert window.repo_view.list.hasFocus()


def test_with_a_patch_the_patches_open(qtbot, start, teams, tmp_path):
    path = tmp_path / "one.patch"
    path.write_bytes(teams[0].patch({3: "new"}))
    window = start(teams, path)
    assert window.shows_patches() and window.patches_button.isChecked()
    assert window.repo_view is None and not window.repos.look_of(teams[0].repo)


def test_a_patch_later_leads_to_the_patches(qtbot, start, teams, tmp_path):
    window = start([teams[0]])
    path = tmp_path / "one.patch"
    path.write_bytes(teams[0].patch({3: "new"}))
    window.open_path(str(path))
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=WAIT)
    assert window.shows_patches() and window.current_tab().review is not None


def test_the_order_of_the_modes(qtbot, start, teams):
    window = start(teams)
    buttons = [window.repos_button, window.patches_button, window.build_button]
    buttons.append(window.history_button)
    assert [b.accessibleName() for b in buttons] == ["Repositories", "Patches", "Builds", "History"]
    assert [b.y() for b in buttons] == sorted(b.y() for b in buttons)
    window.show_history()
    qtbot.keyClick(window, Qt.Key.Key_A, Qt.KeyboardModifier.AltModifier)
    assert window.shows_repos()
    window.show_patches()
    assert window.front_panels() is None and not window.repos.active


def test_without_repositories(qtbot, start, teams, monkeypatch):
    window = start([])
    view = window.repo_view
    assert view.stack.currentIndex() == 1 and not view.bar.isVisible()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(teams[0].repo))
    qtbot.mouseClick(view.first_button, LEFT)
    qtbot.waitUntil(lambda: view._finding is None, timeout=WAIT)
    settled(qtbot, window)
    assert window.saved_repos() == [str(teams[0].repo)]
    assert view.stack.currentIndex() == 0 and view.bar.isVisible()
    assert view.status.label.text() == "alpha added" and subjects(view) == ["Start"]


# overview


def test_what_every_repository_is_up_to(qtbot, start, teams, tmp_path):
    alpha, beta, gamma = teams
    alpha.team_pushes(message="Speed up the list")
    alpha.team_pushes(message="Remove a warning")
    beta.team_pushes()
    beta.user_commits()
    (gamma.repo / "main.txt").write_text("edited")
    gone = tmp_path / "gone"
    gone.mkdir()
    store = Store(tmp_path / "settings")
    store.remember(gone)
    gone.rmdir()
    window = start(teams, store=store)
    view = window.repo_view
    assert listed(view) == [
        "All repositories", "alpha", "beta", "gone", "gamma"
    ]  # fmt: skip
    assert rows(view)["alpha"].pull == 2 and rows(view)["alpha"].branch == "main"
    assert words(view, "beta") == "1 behind 1 ahead"
    assert words(view, "gone") == "Folder missing"
    assert words(view, "gamma").startswith("1 changed")
    assert view.panel_header.note.text() == "4"
    assert numbers(view) == {"updates": 1, "unpushed": 1, "changed": 1, "problems": 2}
    assert label(view.main_button) == "Pull all 1" and view.main_button.isEnabled()
    # the number is only on the button of the mode while another one is in front
    assert window.repos_button.count == 0
    window.show_patches()
    qtbot.waitUntil(lambda: window.repos_button.count == 1)


def test_the_commits_of_all_repositories(qtbot, start, teams):
    alpha, beta, _ = teams
    alpha.team_pushes(message="Speed up the list")
    beta.team_pushes(message="Remove a warning")
    window = start(teams)
    view = window.repo_view
    assert set(subjects(view)[:2]) == {"Speed up the list", "Remove a warning"}
    total = len(subjects(view))
    assert view.new_button.text() == "New 2"
    view.new_button.click()
    assert len(subjects(view)) == 2
    view.new_button.click()
    view.search.setText("mate alpha")
    qtbot.waitUntil(lambda: subjects(view) == ["Speed up the list"])
    assert view.search.note == "1"
    view.search.setText("nothing like that")
    qtbot.waitUntil(lambda: view.commit_stack.currentIndex() == 1)
    assert view.nothing_text.text() == "No match" and view.detail.commit is None
    view.search.clear()
    qtbot.waitUntil(lambda: len(subjects(view)) == total)
    box = view.people
    people = [box.itemText(i) for i in range(box.count())]
    assert people[0] == "All" and set(people[1:]) == {"Someone", "Mate Alpha", "Mate Beta"}
    counts = [box.itemData(i, ROLE_INFO) for i in range(box.count())]
    assert counts[0] == sum(counts[1:]) == total and counts[people.index("Mate Alpha")] == 1
    view.people.setCurrentIndex(people.index("Mate Alpha"))
    view._person_picked()
    assert subjects(view) == ["Speed up the list"]


def test_one_repository_and_its_commit(qtbot, start, teams):
    alpha = teams[0]
    alpha.team_pushes({30: "by the team"}, message="Speed up the list\n\nIt was slow.")
    window = start(teams)
    view = window.repo_view
    click(qtbot, view, "alpha")
    assert view.chosen == [str(alpha.repo)]
    heads = [r for r in view.commits.rows() if isinstance(r, Head)]
    assert [(r.text, r.note) for r in heads] == [("Today", "Not pulled"), ("Today", "")]
    detail = view.detail
    qtbot.waitUntil(lambda: detail.details is not None, timeout=WAIT)
    assert detail.subject.text() == "Speed up the list" and detail.body.text() == "It was slow."
    assert detail.author.text() == "Mate Alpha"
    assert not view.pages.isTabEnabled(PAGE_CHANGES)
    # the lines are there without another click, and the name of the file leads to both versions
    qtbot.waitUntil(lambda: bool(detail.feed.files), timeout=WAIT)
    assert detail.feed.count() == 1 and "by the team" in detail.feed.toPlainText()
    place = detail.feed.icon_area(detail.feed.head_area(0)).center().toPoint()
    qtbot.mouseClick(detail.feed.viewport(), LEFT, pos=place)
    assert view.pages.currentIndex() == PAGE_CHANGES
    qtbot.waitUntil(lambda: bool(view.changes.diff.rendered.left), timeout=WAIT)
    assert view.changes.title.text() == "other.txt" and len(view.changes.diff.changes) == 1
    # nothing of that touched the repository
    assert alpha.subjects() == ["Start"] and not alpha.changed()
    qtbot.keyClick(view.changes, Qt.Key.Key_Escape)
    assert view.pages.currentIndex() == PAGE_COMMITS
    view.commits.setCurrentIndex(view.commits.model().index(len(view.commits.rows()) - 1))
    assert view.changes.file is None and not view.pages.isTabEnabled(PAGE_CHANGES)


def test_files_and_changes_with_the_keyboard(qtbot, start, teams):
    alpha = teams[0]
    (alpha.mate / "zebra.txt").write_text("one\n")
    alpha.team_pushes({3: "a", 40: "b"}, message="Two files")
    window = start([alpha])
    view = window.repo_view
    qtbot.waitUntil(lambda: view.detail.details is not None, timeout=WAIT)
    qtbot.keyClick(window, Qt.Key.Key_F8)
    qtbot.waitUntil(lambda: len(view.changes.diff.changes) == 2, timeout=WAIT)
    assert view.changes.file.path == "other.txt"
    qtbot.keyClick(window, Qt.Key.Key_F6)
    assert view.changes.diff.change_index == 1
    qtbot.keyClick(window, Qt.Key.Key_F6)
    assert window.notice.text() == "First change"
    qtbot.keyClick(window, Qt.Key.Key_F8)
    assert view.changes.file.path == "zebra.txt"
    qtbot.keyClick(window, Qt.Key.Key_F8)
    assert view.changes.file.path == "other.txt" and window.notice.text() == "First file"
    qtbot.waitUntil(lambda: window.idle() and view.changes._job is None, timeout=WAIT)


def test_enter_opens_a_commit_that_is_still_read(qtbot, start, teams):
    window = start([teams[0]])
    view = window.repo_view
    view.detail.commit = None
    view.detail._seen.clear()
    view.detail.show_commit(view.commits.current())
    assert view.detail.details is None
    qtbot.keyClick(view.commits, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: view.pages.currentIndex() == PAGE_CHANGES, timeout=WAIT)
    qtbot.waitUntil(lambda: view.changes._job is None and bool(view.changes.diff.rendered.right))


# pulls


def test_pull_one_with_its_button(qtbot, start, teams):
    alpha, beta, _ = teams
    alpha.team_pushes(message="Speed up the list")
    beta.team_pushes()
    window = start(teams)
    view = window.repo_view
    rect = view.list.visualItemRect(item_of(view, "alpha"))
    pill = RepoDelegate.pill(rect, rows(view)["alpha"])
    qtbot.mouseClick(view.list.viewport(), LEFT, pos=pill.center())
    # the other repositories stay chosen
    assert view.chosen == []
    settled(qtbot, window)
    assert alpha.subjects() == ["Speed up the list", "Start"] and beta.subjects() == ["Start"]
    assert words(view, "alpha").startswith("1 pulled") and rows(view)["alpha"].pull == 0
    assert view.status.label.text() == "alpha pulled, 1 commit" and view.status.tone == "ok"
    # it keeps its place, so the next one is where it was
    assert listed(view)[1:3] == ["alpha", "beta"]
    pulled = next(c for c in window.repos.look_of(alpha.repo).commits if not c.outgoing)
    assert pulled.new and not pulled.incoming


def test_pull_all(qtbot, start, teams):
    alpha, beta, gamma = teams
    for team in teams:
        team.team_pushes({5: "theirs"}, file="main.txt")
    (beta.repo / "main.txt").write_text(text({5: "mine"}))
    window = start(teams)
    view = window.repo_view
    assert label(view.main_button) == "Pull all 3"
    qtbot.mouseClick(view.main_button, LEFT)
    assert not view.main_button.isEnabled() and view.status.working
    settled(qtbot, window)
    assert alpha.subjects()[0] == gamma.subjects()[0] == "Teamwork"
    assert beta.subjects() == ["Start"] and "mine" in (beta.repo / "main.txt").read_text()
    assert view.status.label.text() == "Pulled 2 repositories, 2 commits, not pulled: beta"
    assert "blocked by local changes: main.txt" in view.status.label.toolTip()
    assert rows(view)["beta"].state == "look"
    view.status.action.click()
    assert view.chosen == [str(beta.repo)]
    assert "blocked by local changes: main.txt" in view.problem.text()


def test_pull_the_chosen_ones(qtbot, start, teams):
    for team in teams:
        team.team_pushes()
    window = start(teams)
    view = window.repo_view
    click(qtbot, view, "alpha")
    click(qtbot, view, "beta", Qt.KeyboardModifier.ControlModifier)
    assert len(view.chosen) == 2
    assert label(view.main_button) == "Pull 2" and label(view.all_button) == "Pull all 3"
    assert view.main_button.toolTip().startswith("Pull 2 repositories")
    qtbot.keyClick(window, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    settled(qtbot, window)
    assert [len(team.subjects()) for team in teams] == [2, 2, 1]


def test_own_and_new_commits_are_not_merged(qtbot, start, teams):
    alpha = teams[0]
    alpha.team_pushes()
    alpha.user_commits()
    window = start(teams)
    view = window.repo_view
    click(qtbot, view, "alpha")
    assert not view.main_button.isEnabled()
    assert view.main_button.toolTip() == "Has to be merged in your Git program"
    assert "FlowCodr does not merge them" in view.problem.text()
    view.pull_all()
    assert view.status.label.text() == "Nothing to pull" and alpha.subjects() == ["Own", "Start"]


def test_a_server_that_is_away(qtbot, start, teams):
    teams[0].goes_offline()
    window = start(teams)
    view = window.repo_view
    assert words(view, "alpha").startswith("Server not reached")
    teams[0].goes_offline(False)
    teams[0].team_pushes()
    qtbot.keyClick(window, Qt.Key.Key_F5, Qt.KeyboardModifier.ControlModifier)
    settled(qtbot, window)
    assert rows(view)["alpha"].pull == 1


def test_commits_of_other_programs_appear(qtbot, start, teams):
    window = start(teams)
    view = window.repo_view
    teams[1].user_commits()
    window.repos.watch()
    qtbot.waitUntil(lambda: "Own" in subjects(view), timeout=WAIT)
    settled(qtbot, window)
    assert words(view, "beta").startswith("1 not pushed")


def test_a_pull_waits_for_a_patch(qtbot, start, teams, monkeypatch):
    alpha = teams[0]
    alpha.team_pushes()
    window = start(teams)
    busy = [True]
    monkeypatch.setattr(window, "patches_running", lambda root: busy[0])
    window.repo_view.pull([str(alpha.repo)])
    qtbot.wait(50)
    assert window.repos.pulling(alpha.repo) == "waiting" and alpha.subjects() == ["Start"]
    assert window.repo_view.main_button.stops
    assert not window.close() and window.isVisible()
    busy[0] = False
    window.job_finished()
    settled(qtbot, window)
    assert len(alpha.subjects()) == 2


def test_a_pull_next_to_a_patch_that_works(qtbot, start, teams, tmp_path, monkeypatch):
    path = tmp_path / "one.patch"
    path.write_bytes(teams[0].patch({3: "new"}))
    window = start([teams[0]], path)
    tab = window.current_tab()
    monkeypatch.setattr(tab, "_doing", "apply")
    monkeypatch.setattr(tab, "_ticket", 4)
    from flowcodr.repos import Pull

    assert window.may_write(Pull(str(teams[0].repo)))


def test_waiting_pulls_can_be_left_out(qtbot, start, teams, monkeypatch):
    teams[0].team_pushes()
    window = start(teams)
    monkeypatch.setattr(window, "patches_running", lambda root: True)
    monkeypatch.setattr("flowcodr.actionbar.SETTLE", 0.0)
    button = window.repo_view.main_button
    window.repo_view.pull_all()
    assert button.stops and button.text() == "Stop"
    button.click()
    assert not button.stops and button.text() == "Pull all"
    assert not window.repos.pulls_running() and teams[0].subjects() == ["Start"]
    assert rows(window.repo_view)["alpha"].pull == 1 and not window.repo_view.status.working


def test_a_patch_waits_for_a_pull(qtbot, start, teams):
    from flowcodr.repos import Pull

    window = start(teams)
    root = str(teams[0].repo)
    window.repos._pulls["x"] = Pull(root)
    try:
        for kind in ("write", "check", "scan"):
            assert not window.may_start(object(), kind, root)
    finally:
        window.repos._pulls.clear()


def test_a_pulled_repository_checks_its_patch_again(qtbot, start, teams, tmp_path):
    alpha = teams[0]
    path = tmp_path / "one.patch"
    path.write_bytes(alpha.patch({3: "new"}))
    window = start([alpha], path)
    tab = window.current_tab()
    old = tab.review
    assert old is not None
    alpha.team_pushes()
    window.show_repos()
    window.repo_view.check_chosen()
    settled(qtbot, window)
    window.repo_view.primary()
    settled(qtbot, window)
    assert tab.review is not None and tab.review is not old
    assert (
        tab.review.repo.head.decode().strip()
        == run(alpha.repo, "rev-parse", "HEAD").decode().strip()
    )


def test_an_open_merge(qtbot, start, teams):
    alpha = teams[0]
    alpha.team_pushes({5: "theirs"}, file="main.txt")
    (alpha.repo / "main.txt").write_text(text({5: "mine"}))
    run(alpha.repo, "commit", "-qam", "Mine")
    run(alpha.repo, "fetch", "-q")
    with pytest.raises(CalledProcessError):
        run(alpha.repo, "merge", "-q", "origin/main")
    window = start(teams)
    view = window.repo_view
    assert words(view, "alpha").startswith("1 conflict") and rows(view)["alpha"].pull == 0
    click(qtbot, view, "alpha")
    assert view.problem.text().startswith("Merge not finished")
    assert not view.main_button.isEnabled()


def test_a_branch_without_a_server_is_asked_once(qtbot, start, teams, monkeypatch):
    run(teams[0].repo, "checkout", "-qb", "only-here")
    window = start(teams)
    asked = []
    real = window.look_for_updates
    monkeypatch.setattr(
        window, "look_for_updates", lambda root, **o: asked.append(root) or real(root, **o)
    )
    for _ in range(3):
        window.repos.watch()
        qtbot.waitUntil(lambda: window.repos._watching is None)
    window.repos.came_back()
    settled(qtbot, window)
    assert not asked and "Only here" in words(window.repo_view, "alpha")
    assert window.repo_view.status.label.text() == "Everything up to date"


def test_the_window_closes_while_everything_is_read(qtbot, tmp_path, teams):
    store = Store(tmp_path / "settings")
    for team in teams:
        store.remember(team.repo)
    window = MainWindow(store)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: bool(window.repos._looking), timeout=WAIT)
    window.repo_view.add_folders([tmp_path])
    assert window.close()
    assert not window.repos._looking or all(j.isFinished() for j in window.repos._looking.values())


# what was seen


def test_a_new_commit_is_not_new_after_a_click(qtbot, start, teams):
    alpha = teams[0]
    window = start(teams)
    window.close()
    # commits of the same second have no order between two repositories
    time.sleep(1.1)
    for subject in ("First", "Second"):
        alpha.team_pushes(message=subject)
    run(alpha.repo, "pull", "-q", "--ff-only")
    view = start([], store=window.store).repo_view
    commits = view.commits
    # it is on screen because the list opened, and nobody chose it
    assert view.new_button.text() == "New 2" and commits.current().new
    rect = commits.visualRect(commits.currentIndex())
    qtbot.mouseClick(commits.viewport(), LEFT, pos=rect.center())
    assert view.new_button.text() == "New 1"
    # the list of the new ones does not end while somebody goes through it
    view.new_button.click()
    qtbot.keyClick(commits, Qt.Key.Key_Down)
    assert view.new_button.text() == "New 2" and len(subjects(view)) == 2
    view.new_button.click()
    assert not view.new_button.isVisible() and not view.seen_button.isVisible()


def test_new_commits_until_the_next_start(qtbot, start, teams):
    alpha = teams[0]
    window = start(teams)
    assert not window.repo_view.new_button.isVisible()
    window.close()
    alpha.team_pushes(message="While away")
    run(alpha.repo, "pull", "-q", "--ff-only")
    window = start([], store=window.store)
    view = window.repo_view
    assert view.new_button.text() == "New 1" and view.seen_button.isVisible()
    qtbot.mouseClick(view.seen_button, LEFT)
    assert not view.new_button.isVisible() and not view.seen_button.isVisible()
    window.close()
    window = start([], store=window.store)
    assert not window.repo_view.new_button.isVisible()


# the list


def test_a_folder_with_several_is_added(qtbot, start, teams, tmp_path):
    window = start([])
    view = window.repo_view
    view.add_folders([tmp_path])
    qtbot.waitUntil(lambda: view._finding is None, timeout=WAIT)
    settled(qtbot, window)
    names = {Path(root).name for root in window.saved_repos()}
    assert names == {"alpha", "beta", "gamma", "alpha-mate", "beta-mate", "gamma-mate"}
    assert view.status.label.text() == "6 repositories added"
    plain = tmp_path / "plain"
    plain.mkdir()
    view.add_folders([plain])
    qtbot.waitUntil(lambda: view._finding is None, timeout=WAIT)
    assert view.status.label.text() == "No repository in plain"
    view.add_folders([teams[0].repo])
    qtbot.waitUntil(lambda: view._finding is None, timeout=WAIT)
    assert view.status.label.text() == "Already in the list"
    settled(qtbot, window)


def test_more_than_the_limit(qtbot, start, teams, tmp_path, monkeypatch):
    monkeypatch.setattr("flowcodr.storage.MAX_REPOSITORIES", 2)
    monkeypatch.setattr("flowcodr.repopage.MAX_REPOSITORIES", 2)
    window = start([teams[0]])
    view = window.repo_view
    view.add_folders([tmp_path])
    qtbot.waitUntil(lambda: view._finding is None, timeout=WAIT)
    assert len(window.saved_repos()) == 2
    assert view.status.label.text() == "Limit of 2 repositories reached, 4 not added"
    settled(qtbot, window)


def test_dropped_folders_are_repositories(qtbot, start, teams, tmp_path):
    window = start([teams[0]])
    patch = tmp_path / "one.patch"
    patch.write_bytes(teams[0].patch({3: "new"}))
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(teams[1].repo)), QUrl.fromLocalFile(str(patch))])
    actions = Qt.DropAction.CopyAction
    window.dropEvent(QDropEvent(QPointF(9, 9), actions, data, LEFT, Qt.KeyboardModifier.NoModifier))
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=WAIT)
    assert str(teams[1].repo) in window.saved_repos()


def test_remove_and_undo(qtbot, start, teams):
    window = start(teams)
    view = window.repo_view
    root = str(teams[0].repo)
    window.set_commits_elsewhere([root], True)
    before = window.saved_repos()
    click(qtbot, view, "alpha")
    qtbot.keyClick(view.list, Qt.Key.Key_Delete)
    assert root not in window.saved_repos() and not window.commits_elsewhere(root)
    assert "alpha" not in rows(view) and view.chosen == []
    assert view.status.label.text() == "alpha removed from the list"
    settled(qtbot, window)
    view.status.action.click()
    settled(qtbot, window)
    assert window.saved_repos() == before and window.commits_elsewhere(root)
    assert view.chosen == [root] and teams[0].repo.is_dir() and subjects(view) == ["Start"]


def test_the_only_repository_stays_chosen(qtbot, start, teams):
    window = start([teams[0]])
    view = window.repo_view
    assert listed(view) == ["alpha"]
    click(qtbot, view, "alpha", Qt.KeyboardModifier.ControlModifier)
    assert view.chosen == view._selected_roots() == [str(teams[0].repo)]


def test_remove_missing(qtbot, start, teams):
    window = start(teams)
    view = window.repo_view
    shutil.rmtree(teams[2].repo)
    menu = QMenu()
    view.sidebar.fill_menu(menu)
    assert not next(a for a in menu.actions() if a.text() == "Remove missing").isEnabled()
    window.repos._read_all = None
    window.repos.came_back()
    settled(qtbot, window)
    assert words(view, "gamma") == "Folder missing"
    view.sidebar.fill_menu(menu)
    next(a for a in menu.actions() if a.text() == "Remove missing").trigger()
    assert str(teams[2].repo) not in window.saved_repos() and len(window.saved_repos()) == 2


def test_a_folder_that_comes_back(qtbot, start, teams, tmp_path):
    window = start(teams)
    view = window.repo_view
    teams[2].repo.rename(tmp_path / "elsewhere")
    window.repos.watch()
    qtbot.waitUntil(lambda: words(view, "gamma") == "Folder missing", timeout=WAIT)
    (tmp_path / "elsewhere").rename(teams[2].repo)
    window.repos.watch()
    qtbot.waitUntil(lambda: words(view, "gamma") != "Folder missing", timeout=WAIT)
    settled(qtbot, window)


def test_the_options_of_repositories(qtbot, start, teams, monkeypatch):
    window = start(teams)
    view = window.repo_view
    roots = [str(team.repo) for team in teams[:2]]
    menu = QMenu()
    view._fill_repo_menu(menu, roots)
    updates, only, muted = menu.actions()
    assert updates.isChecked() and not only.isChecked()
    assert not muted.isChecked()
    muted.trigger()
    assert all(map(window.notifier.is_muted, roots))
    updates.trigger()
    only.trigger()
    assert not any(map(window.checks_updates, roots)) and all(map(window.commits_elsewhere, roots))
    assert set(window.store.get("skip_update_check")) == set(roots)
    teams[0].team_pushes()
    asked = []
    real = window.look_for_updates
    monkeypatch.setattr(
        window, "look_for_updates", lambda root, **o: asked.append(root) or real(root, **o)
    )
    window._update_states.clear()
    window.repos.refresh()
    settled(qtbot, window)
    # only the third one is asked by itself
    assert asked == [str(teams[2].repo)] and rows(view)["alpha"].pull == 0
    click(qtbot, view, "alpha")
    view.check_chosen()
    settled(qtbot, window)
    assert rows(view)["alpha"].pull == 1


def test_the_order_of_the_list(qtbot, start, teams, monkeypatch):
    monkeypatch.setenv("GIT_COMMITTER_DATE", f"{int(time.time()) + 5} +0000")
    teams[2].team_pushes()
    window = start(teams)
    view = window.repo_view
    assert listed(view) == ["All repositories", "gamma", "alpha", "beta"]
    view.sidebar.choose_group("status")
    assert listed(view)[1:4] == ["Updates", "gamma", "No updates"]
    view.sidebar.choose_group("none")
    view.sidebar.choose_sort("name")
    assert listed(view) == ["All repositories", "alpha", "beta", "gamma"]
    view.sidebar.choose_sort("latest")
    assert listed(view)[1] == "gamma"
    qtbot.waitUntil(lambda: window.store.get("repo_list", {}).get("sort") == "latest")


def test_rows_stay_under_the_mouse(qtbot, start, teams, monkeypatch):
    window = start(teams)
    view = window.repo_view
    under = [True]
    monkeypatch.setattr(view.list.viewport(), "underMouse", lambda: under[0])
    teams[2].team_pushes()
    view.check_chosen()
    settled(qtbot, window)
    assert listed(view) == ["All repositories", "alpha", "beta", "gamma"]
    assert rows(view)["gamma"].pull == 1
    under[0] = False
    view.mouse_left()
    assert listed(view)[1:3] == ["gamma", "alpha"]


def test_a_short_trip_reads_only_what_changed(qtbot, start, teams, monkeypatch):
    window = start(teams)
    looked, real = [], window.repos._look_at
    monkeypatch.setattr(
        window.repos, "_look_at", lambda key, root: looked.append(root) or real(key, root)
    )
    window.show_patches()
    (teams[0].repo / "main.txt").write_text("edited")
    window._repository_written(None, str(teams[0].repo))
    teams[1].user_commits()
    assert not looked
    window.show_repos()
    settled(qtbot, window)
    assert sorted(looked) == [str(teams[0].repo), str(teams[1].repo)]
    assert "1 changed" in words(window.repo_view, "alpha")
    assert "1 not pushed" in words(window.repo_view, "beta")


def test_a_dropped_folder_with_patches(qtbot, start, teams, tmp_path):
    folder = tmp_path / "patches"
    folder.mkdir()
    (folder / "one.patch").write_bytes(teams[0].patch({3: "new"}))
    window = start([teams[0]])
    window.repo_view.add_folders([folder], lambda: window.open_paths([str(folder)]))
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=WAIT)
    assert window.shows_patches()


def test_nothing_runs_behind_another_view(qtbot, start, teams):
    window = start(teams)
    window.show_patches()
    assert not window.repos.active and not window.repos._timer.isActive()
    asked = []
    window.repos.changed.connect(asked.append)
    window.repos.came_back()
    window.repos.written(str(teams[0].repo))
    qtbot.wait(100)
    assert not asked and not window.repos.busy()


def test_the_menus_and_the_clipboard(qtbot, start, teams, monkeypatch):
    window = start(teams)
    view = window.repo_view
    seen = []

    class Menu(QMenu):
        def exec(self, *place):
            seen.append([action.text() for action in self.actions()])

    monkeypatch.setattr("flowcodr.repopage.QMenu", Menu)
    monkeypatch.setattr("flowcodr.commitview.QMenu", Menu)
    click(qtbot, view, "alpha")
    view._show_repo_menu(view.list.visualItemRect(item_of(view, "alpha")).center())
    assert seen[-1][:3] == ["Pull", "Push", "Check now"] and seen[-1][-1].startswith("Remove")
    assert "Open terminal" in seen[-1] and "Open in browser" not in seen[-1]
    assert {"Check for updates", "Only apply", "Applied patches"} <= set(seen[-1])
    qtbot.waitUntil(lambda: view.detail.details is not None, timeout=WAIT)
    view._show_commit_menu(view.commits.visualRect(view.commits.currentIndex()).center())
    assert seen[-1] == ["Copy commit ID\tCtrl+C", "Copy message"]
    view.detail.id_button.click()
    assert QApplication.clipboard().text() == view.detail.commit.oid


def test_git_is_missing(qtbot, tmp_path, teams, monkeypatch):
    from flowcodr.git import GitError

    def missing(*args):
        raise GitError("Git was not found. Choose git.exe in the settings.")

    monkeypatch.setattr("flowcodr.window.Git", missing)
    store = Store(tmp_path / "settings")
    store.remember(teams[0].repo)
    window = MainWindow(store)
    qtbot.addWidget(window)
    window.show()
    settled(qtbot, window)
    view = window.repo_view
    assert view.status.tone == "error" and "Git was not found" in view.status.label.text()
    assert view.nothing_text.text() == "Git not found"
    view.check_chosen()
    view.pull_all()
    view.add_folders([tmp_path])


# words


def test_times():
    now = time.mktime((2026, 12, 31, 15, 0, 0, 0, 0, -1))
    assert ago(now - 5, now) == "now"
    assert ago(now + 90, now) == "now"
    assert ago(now - 300, now) == "5 min ago"
    assert ago(now - 3 * 3600, now) == "3 h ago"
    assert ago(now - 24 * 3600, now) == "yesterday"
    assert ago(now - 3 * 24 * 3600, now) == "3 days ago"
    assert ago(now - 30 * 24 * 3600, now) == "2026-12-01"


def test_days_and_people():
    today = date(2026, 12, 31)
    assert day_name(date(2027, 1, 1), today) == day_name(today, today) == "Today"
    assert day_name(date(2026, 12, 30), today) == "Yesterday"
    assert day_name(date(2026, 12, 28), today) == "Monday"
    assert day_name(date(2026, 12, 24), today) == "Thursday"
    assert day_date(today, today) == "Thursday, 31 December"
    assert day_date(date(2026, 12, 28), today) == "28 December"
    assert day_date(date(2025, 3, 2), today) == "2 March 2025"
    assert full_date(date(2026, 12, 1)) == "Tuesday, 1 December 2026"
    assert initials("Mara Lind") == "ML" and initials("flowden") == "F"
    assert initials("flowden-dev") == "FD" and initials("[bot]") == "?" and initials("") == "?"


def test_heads():
    now = int(time.time())
    new = Commit("r", "a" * 40, "A", "", now, now, "new", incoming=True)
    old = Commit("r", "b" * 40, "B", "", 1, 1, "old")
    today = date(2026, 12, 31)
    assert with_heads([new, old], True)[0].note == "Not pulled"
    first = with_heads([new, old], False)[0]
    assert (first.text, first.note) == ("Today", "") and first.date
    # commits of one repository are under their days from the start, pulled or not
    several = [
        Commit("r", str(i) * 40, "A", "", 0, now - i * 86400, "n", incoming=True) for i in (0, 1, 2)
    ]
    assert [r.note for r in with_heads(several, True) if isinstance(r, Head)] == ["Not pulled"] * 3
    assert with_heads([], True, "r")[-1].root == "r"
    assert with_heads([], True, work=[old], today=today)[0] == Head("Not committed")


def test_the_same_name_twice(qtbot, start, teams, tmp_path):
    other = tmp_path / "copies" / "alpha"
    other.parent.mkdir()
    run(tmp_path, "clone", "-q", str(teams[0].server), str(other))
    window = start([teams[0], teams[1], other])
    names = set(rows(window.repo_view)) - {"All repositories"}
    assert names == {"copies/alpha", f"{tmp_path.name}/alpha", "beta"}


def test_a_row_without_updates_has_no_button():
    from PySide6.QtCore import QRect

    assert not RepoDelegate.pill(QRect(0, 0, 300, 48), Row("r")).isValid()
    assert not RepoDelegate.pill(QRect(0, 0, 300, 48), Row("", pull=3)).isValid()


# the bar


def test_a_number_shows_what_it_counts(qtbot, start, teams):
    alpha, beta, gamma = teams
    alpha.team_pushes(message="Speed up the list")
    beta.user_commits()
    (gamma.repo / "main.txt").write_text("edited")
    window = start(teams)
    view = window.repo_view
    assert numbers(view) == {"updates": 1, "unpushed": 1, "changed": 1, "problems": 0}
    assert not view.figures["problems"].isEnabled()

    def shown():
        return [row.name for row in view._rows()]

    for name, repository, commits in (
        ("updates", "alpha", ["Speed up the list"]),
        ("unpushed", "beta", ["Own"]),
        ("changed", "gamma", ["1 changed file"]),
    ):
        view.figures[name].click()
        assert shown() == ["All repositories", repository] and subjects(view) == commits
        assert view.figures[name].isChecked() and view.panel_header.note.text() == "1 of 3"
    view.figures["changed"].click()
    assert len(shown()) == 4 and "Start" in subjects(view)
    # the last one is done, so everything is back
    view.figures["updates"].click()
    view.pull_all()
    settled(qtbot, window)
    assert view._figure == "" and len(shown()) == 4 and not view.figures["updates"].isEnabled()


def test_changed_files_are_the_first_line(qtbot, start, teams):
    alpha = teams[0]
    (alpha.repo / "main.txt").write_text(text({5: "mine"}))
    (alpha.repo / "note.txt").write_text("one\ntwo\n")
    window = start(teams)
    view = window.repo_view
    click(qtbot, view, "alpha")
    first = view.commits.rows()[1]
    assert first.oid == WORK and first.subject == "2 changed files"
    # the latest commit is shown until somebody asks for the changes
    assert view.commits.current().subject == "Start"
    qtbot.keyClick(view.commits, Qt.Key.Key_Home)
    qtbot.keyClick(view.commits, Qt.Key.Key_Up)
    assert view.commits.current() == first
    detail = view.detail
    qtbot.waitUntil(lambda: detail.details is not None, timeout=WAIT)
    assert detail.subject.text() == "Not committed" and not detail.id_button.isVisible()
    found = {file.path: file.counts for file in detail.details.files}
    assert found == {"main.txt": (1, 1), "note.txt": (0, 2)}
    view._open_changes()
    qtbot.waitUntil(lambda: bool(view.changes.diff.rendered.right), timeout=WAIT)
    assert view.changes.file.path == "main.txt" and len(view.changes.diff.changes) == 1
    # another edit shows up in the file on screen
    time.sleep(1.1)
    (alpha.repo / "main.txt").write_text(text({5: "mine", 30: "more"}))
    window.repos.look([str(alpha.repo)])
    qtbot.waitUntil(lambda: len(view.changes.diff.changes) == 2, timeout=WAIT)
    run(alpha.repo, "checkout", "--", "main.txt")
    window.repos.look([str(alpha.repo)])
    qtbot.waitUntil(lambda: view.pages.currentIndex() == PAGE_COMMITS, timeout=WAIT)
    settled(qtbot, window)
    assert view.changes.file is None


def test_push_with_the_secret_check(qtbot, start, teams, monkeypatch):
    alpha, beta, _ = teams
    alpha.user_commits()
    beta.user_commits()
    beta.team_pushes()
    window = start(teams)
    view = window.repo_view
    assert not view.push_button.isEnabled()
    click(qtbot, view, "beta")
    assert not view.push_button.isEnabled() and "merged" in view.push_button.toolTip()
    click(qtbot, view, "alpha")
    assert label(view.push_button) == "Push 1" and view.push_button.isEnabled()
    checked = []
    real = window.engine.leaks_in_push
    monkeypatch.setattr(window.engine, "leaks_in_push", lambda *a: checked.append(a[0]) or real(*a))
    qtbot.mouseClick(view.push_button, LEFT)
    settled(qtbot, window)
    assert checked == [Path(alpha.repo)]
    assert view.status.label.text() == "alpha pushed, 1 commit" and view.status.tone == "ok"
    run(alpha.mate, "pull", "-q")
    assert run(alpha.mate, "log", "-1", "--format=%s").strip() == b"Own"
    assert not view.push_button.isEnabled() and numbers(view)["unpushed"] == 1


def test_a_secret_is_not_pushed(qtbot, start, teams, monkeypatch):
    alpha = teams[0]
    (alpha.repo / "keys.txt").write_text(f"token = {GITHUB}\n")
    run(alpha.repo, "add", ".")
    run(alpha.repo, "commit", "-qm", "Keys")
    window = start(teams)
    view = window.repo_view
    asked = []
    answer = [False]
    monkeypatch.setattr(window, "ask_about_push", lambda *a: asked.append(a) or answer[0])
    click(qtbot, view, "alpha")
    view.push()
    settled(qtbot, window)
    assert asked[0][0] == "alpha" and len(asked[0][1]) == 1
    assert view.status.label.text() == "alpha not pushed" and view.push_button.isEnabled()
    before = run(alpha.server, "log", "-1", "--format=%s", "main").strip()
    assert before == b"Start"
    # the server is away, and the reason is above the commits
    answer[0] = True
    alpha.goes_offline()
    view.push()
    settled(qtbot, window)
    assert view.status.tone == "error" and "Push failed" in view.problem.text()


def test_the_day_stays_in_sight(qtbot, start, teams):
    window = start([teams[0]])
    view = window.repo_view
    now = int(time.time())
    commits = [
        Commit("r", f"{i:040}", "A", "", 0, now - (i // 20) * 86400, f"n{i}") for i in range(60)
    ]
    view.commits.show_rows(with_heads(commits, True), False)
    bar = view.commits.verticalScrollBar()
    assert view.commits.pinned() is None
    bar.setValue(10 * view.commits.LINE)
    assert view.commits.pinned().text == "Today"
    bar.setValue(30 * view.commits.LINE)
    assert view.commits.pinned().text == "Yesterday"
    # the arrow keys never put a commit below the line of its day
    view.commits.setCurrentIndex(view.commits.model().index(31))
    view.commits.setCurrentIndex(view.commits.model().index(28))
    rect = view.commits.visualRect(view.commits.currentIndex())
    assert rect.top() >= view.commits.LINE
    day = date.fromtimestamp(now - 2 * 86400)
    assert view.commits.show_day(day) and view.commits.current().subject == "n40"
    assert not view.commits.show_day(date(2001, 1, 1))
    view.commits.grab()


def test_after_midnight(qtbot, start, teams, monkeypatch):
    window = start([teams[0]])
    view = window.repo_view
    assert view.commits.rows()[0].text == "Today"

    class Tomorrow(date):
        @classmethod
        def today(cls):
            return date.fromordinal(date.today().toordinal() + 1)

    monkeypatch.setattr("flowcodr.repopage.date", Tomorrow)
    view._tick()
    assert view.commits.rows()[0].text == "Yesterday"


def test_the_activity(qtbot, start, teams):
    window = start(teams)
    view = window.repo_view
    # the same commit in several clones counts once
    total = len(subjects(view))
    assert view.activity.counts[-1] == sum(view.activity.counts) == total
    assert view.activity.words(13).startswith(f"{total} commit")
    click(qtbot, view, "alpha")
    assert view.activity.counts[-1] == 1
    view.commits.clearSelection()
    place = QPoint(8 + 13 * view.activity.STEP + 3, 20)
    qtbot.mouseClick(view.activity, LEFT, pos=place)
    assert view.commits.current().subject == "Start" and view.commits.hasFocus()


def test_a_narrow_window_keeps_the_actions(qtbot, start, teams):
    window = start(teams)
    view = window.repo_view
    click(qtbot, view, "alpha")
    window.resize(window.minimumWidth(), 700)
    qtbot.wait(50)
    assert view.main_button.isVisible() and view.push_button.isVisible()
    shown = [part for part in view.bar._parts if part.isVisible()]
    assert max(part.geometry().right() for part in shown) <= view.bar.width()
    ends = [(part.x(), part.geometry().right()) for part in shown]
    assert all(left[1] < right[0] for left, right in zip(ends, ends[1:], strict=False))


def test_a_new_tag_of_the_commit_on_screen(qtbot, teams, start):
    alpha = teams[0]
    window = start([alpha])
    view = window.repo_view
    qtbot.waitUntil(lambda: view.detail.details is not None, timeout=WAIT)
    assert view.detail.tags.isHidden()
    for name in ("v1.0.0", "a-very-long-name-of-a-release-candidate"):
        run(alpha.repo, "tag", name)
    view.repos.refresh()
    settled(qtbot, window)
    qtbot.waitUntil(lambda: not view.detail.tags.isHidden(), timeout=WAIT)
    assert view.detail.tags.text().endswith("+1")
    assert "v1.0.0" in view.detail.tags.toolTip().split("\n")


def test_going_back_to_a_commit_starts_nothing(qtbot, start, teams, monkeypatch):
    alpha = teams[0]
    (alpha.repo / "news.txt").write_text("one\n")
    run(alpha.repo, "add", ".")
    run(alpha.repo, "commit", "-qm", "Add news")
    window = start(teams)
    view = window.repo_view
    detail = view.detail

    def choose(row):
        view.commits.setCurrentIndex(view.commits.model().index(row, 0))

    rows = [
        i
        for i in range(view.commits.model().rowCount())
        if isinstance(view.commits.model().index(i, 0).data(ROLE_INFO), Commit)
    ][:2]
    for row in rows:
        choose(row)
        qtbot.waitUntil(lambda: detail._job is None and detail._reading is None, timeout=10_000)
    shown = detail.feed.toPlainText()
    started = []
    monkeypatch.setattr("flowcodr.commits.details", lambda *a: started.append(a))
    choose(rows[0])
    assert started == [] and detail.details.commit.oid == detail.commit.oid
    assert detail.feed.toPlainText() != shown
    choose(rows[1])
    assert detail.feed.toPlainText() == shown
