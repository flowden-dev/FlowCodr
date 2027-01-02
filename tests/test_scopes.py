"""Favorites and projects: their colors, what is kept, and what the views show of the list."""

import time
from itertools import combinations

import pytest
from PySide6.QtCore import QObject, QPoint, Qt
from PySide6.QtWidgets import QMenu
from test_history import lines
from test_repository_view import click, listed, settled, start, teams  # noqa: F401

from flowcodr import scopes
from flowcodr.projects import NONE, PALETTE, Project, Projects, Scope, distance, free_color
from flowcodr.repolist import OWN_COLORS, Row, Section, arranged, by_project, letter, own_color
from flowcodr.scopes import ALL, ProjectDialog, ProjectPopup, Swatches, edit_project
from flowcodr.storage import HistoryEntry, Store
from flowcodr.theme import DARK, LIGHT, PROJECT_COLORS, contrast, mixed, project_shade

LEFT = Qt.MouseButton.LeftButton


class Host(QObject):
    def __init__(self, store, roots):
        super().__init__()
        self.store, self.roots, self.fails = store, roots, False

    def saved_repos(self):
        return list(self.roots)

    def save(self, action):
        if not self.fails:
            action()
        return not self.fails

    def save_later(self, action):
        action()


@pytest.fixture
def host(tmp_path):
    return Host(Store(tmp_path / "settings"), [str(tmp_path / name) for name in "abcd"])


def test_colors_are_given_in_order_and_never_look_alike():
    used = []
    for _ in range(len(PALETTE)):
        used.append(free_color(used))
    assert set(used) == set(PALETTE) and used[:3] == list(PALETTE[:3])
    # the old palette had pairs at half of this distance, and they looked the same
    assert min(distance(a, b) for a, b in combinations(used, 2)) >= 0.08
    # one that is free again comes back, and an own color keeps those like it away
    assert free_color(used[1:3]) == used[0]
    assert free_color(["#4d8eff"]) == PALETTE[1]
    # there are always more, and a broken setting does no harm
    many = []
    for _ in range(60):
        many.append(free_color([*many, "red", None]))
    assert len(set(many)) == 60


def test_colors_can_be_read_in_both_themes():
    # any color may be chosen, so the darkest and the lightest ones have to work too
    for color in (*PROJECT_COLORS, "#000000", "#ffffff", "#200008", "#0000ff", "#ffff00"):
        for ground in (DARK["PANEL"], LIGHT["PANEL"]):
            seen = project_shade(color, ground)
            assert contrast(seen, mixed(seen, ground, 0.12)) >= 4.5, (color, ground)
    # one that can be read already stays what the user chose
    assert project_shade("#ff8a34", DARK["PANEL"]) == "#ff8a34"


def test_an_own_color_has_the_last_place(qtbot):
    swatches = Swatches("#123456", {"#ff8a34": "Game"})
    qtbot.addWidget(swatches)
    assert swatches.colors == [*PALETTE, "#123456"]
    swatches.choose("#654321")
    assert swatches.colors == [*PALETTE, "#654321"] and swatches.color == "#654321"
    swatches.choose(PALETTE[3])
    assert swatches.colors[-1] == "#654321"
    swatches.grab()


def test_a_project_gets_a_color_from_the_picker(qtbot, start, teams, monkeypatch):  # noqa: F811
    window = start(teams[:1])
    dialog = ProjectDialog(window)
    qtbot.addWidget(dialog)
    asked = []
    answers = ["", "#0a141e"]
    monkeypatch.setattr(
        "flowcodr.scopes.choose_color",
        lambda parent, color: (asked.append(color), answers.pop(0))[1],
    )
    before = dialog.swatches.color
    dialog.custom_button.click()
    # closing the picker changes nothing
    assert dialog.swatches.color == before and asked == [before]
    dialog.custom_button.click()
    assert dialog.swatches.color == "#0a141e"
    project = window.projects.create("Own", dialog.swatches.color)
    assert Projects(window).get(project.id).color == "#0a141e"


def test_projects_are_kept(host):
    projects = Projects(host)
    a, b, c, _ = host.roots
    game = projects.create(" Game ", roots=[a, b])
    tools = projects.create("Tools", roots=[b])
    projects.set_favorite([c], True)
    projects.show(Scope(projects=frozenset((tools.id,))))
    again = Projects(host)
    assert again.all() == [game, tools] and game.name == "Game"
    assert [p.name for p in again.of(b)] == ["Game", "Tools"] and again.is_favorite(c)
    assert again.scope == projects.scope and again.scope_name() == "Tools"
    assert again.members(NONE) == [c, host.roots[3]] and again.named("gAmE") == game
    # broken settings are left out
    host.store.set("projects", [{"id": 1, "name": "Game", "color": "blue"}, 7, {"id": "x"}])
    host.store.set("project_repositories", {a: [1, 99, "1"], b: "x"})
    host.store.set("favorites", {"a": 1})
    host.store.set("scope", {"projects": [99], "favorites": "yes"})
    again = Projects(host)
    assert [p.name for p in again.all()] == ["Game"] and again.get(1).color in PALETTE
    assert again.ids(a) == {1} and not again.ids(b) and not again.scope


def test_what_a_scope_shows(host):
    projects = Projects(host)
    a, b, c, d = host.roots
    game, tools = projects.create("Game", roots=[a, b]), projects.create("Tools", roots=[b, c])
    projects.set_favorite([d], True)

    def shown(scope):
        projects.show(scope)
        return [root for root in host.roots if projects.shows(root)]

    assert shown(Scope()) == host.roots
    assert shown(Scope(favorites=True)) == [d]
    assert shown(Scope(projects=frozenset((game.id,)))) == [a, b]
    assert shown(Scope(projects=frozenset((game.id, tools.id)))) == [a, b, c]
    assert projects.scope_name() == "2 projects"
    assert shown(Scope(projects=frozenset((game.id, NONE)))) == [a, b, d]
    # somebody opens one that is left out
    projects.reveal(c)
    assert not projects.scope


def test_a_deleted_project_comes_back(host):
    projects = Projects(host)
    a, b, c, _ = host.roots
    game, tools = projects.create("Game", roots=[a, b]), projects.create("Tools", roots=[b])
    projects.show(Scope(projects=frozenset((game.id,))))
    undo = projects.remove(game.id)
    assert projects.all() == [tools] and not projects.scope and not projects.ids(a)
    # what happened meanwhile stays
    projects.assign(tools.id, [c], True)
    undo()
    assert projects.all() == [game, tools] and projects.members(game.id) == [a, b]
    assert projects.ids(c) == {tools.id} and projects.scope.projects == {game.id}
    assert projects.remove(99) is None


def test_repositories_that_left_and_came_back(host):
    projects = Projects(host)
    a, b, *_ = host.roots
    game = projects.create("Game", roots=[a, b])
    projects.set_favorite([a], True)
    gone = projects.forget([a])
    assert not projects.is_favorite(a) and not projects.ids(a) and projects.ids(b)
    projects.restore(gone)
    assert projects.is_favorite(a) and projects.ids(a) == {game.id}


def test_nothing_changes_without_being_saved(host):
    projects = Projects(host)
    host.fails, told = True, []
    projects.changed.connect(lambda: told.append(1))
    assert projects.create("Game") is None and not projects.all()
    assert not projects.toggle_favorite([host.roots[0]])
    assert not projects.is_favorite(host.roots[0]) and not told


# the list


def test_a_repository_is_once_in_the_list():
    game, tools = Project(1, "Game", PALETTE[0]), Project(2, "Tools", PALETTE[1])
    rows = [Row("a", projects=(game, tools)), Row("b", projects=(tools,)), Row("c")]
    parts = by_project(rows)
    assert [(s.text, [r.root for r in found]) for s, found in parts] == [
        ("Game", ["a"]),
        ("Tools", ["b"]),
        ("No project", ["c"]),
    ]
    shown = arranged(parts, {"project:1"})
    assert [r.text if isinstance(r, Section) else r.root for r in shown] == [
        "Game",
        "Tools",
        "b",
        "No project",
        "c",
    ]
    assert shown[0].closed and shown[0].count == 1
    # a line above everything says nothing
    assert arranged([(Section("rest", "Others"), rows)]) == rows


def test_tiles():
    assert [letter(name) for name in ("app", "team/web", ".github", "--", "ünder")] == list("AWG?Ü")
    assert own_color("App") == own_color("app") and own_color("app") in PALETTE[:OWN_COLORS]


def entries(history):
    return [item.data(0, Qt.ItemDataRole.UserRole) for item in lines(history)]


def names(window):
    return [name for name in listed(window.repo_view) if name in ("alpha", "beta", "gamma")]


def test_the_star_in_a_row(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    view, root = window.repo_view, str(teams[1].repo)
    row = next(row for row in view._rows() if row.name == "beta")
    spot = view.list.itemDelegate().star(view.list.visualItemRect(view.list.item_of(root)), row)
    qtbot.mouseClick(view.list.viewport(), LEFT, pos=spot.center())
    assert window.projects.is_favorite(root) and view.chosen == []
    assert listed(view) == [
        "All repositories",
        "Favorites",
        "beta",
        "Others",
        "alpha",
        "gamma",
    ]
    # its hotkey works for the chosen one, in every view
    click(qtbot, view, "gamma")
    qtbot.keyClick(window, Qt.Key.Key_F, Qt.KeyboardModifier.AltModifier)
    assert names(window) == ["beta", "gamma", "alpha"] and view.chosen == [str(teams[2].repo)]
    view.sidebar.scopes.star_button.click()
    assert names(window) == ["beta", "gamma"] and view.panel_header.note.text() == "2 of 3"
    assert "Favorites" not in listed(view)[1:]
    assert view.sidebar.scopes.star_button.isChecked()
    # all others are back with one step
    view.sidebar.scopes.star_button.click()
    assert len(names(window)) == 3 and view.panel_header.note.text() == "3"


def test_a_filter_is_the_same_in_every_view(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    alpha, beta, gamma = (str(team.repo) for team in teams)
    game = window.projects.create("Game", roots=[alpha])
    tools = window.projects.create("Tools", roots=[beta])
    for root in (alpha, gamma):
        window.store.add_history(HistoryEntry(time.time(), "one.patch", root))
    view = window.repo_view
    view.sidebar.scopes.open()
    popup = view.sidebar.scopes.popup
    assert isinstance(popup, ProjectPopup)
    # a name shows only this project, and a box adds one
    listing = popup.list
    row = listing.visualItemRect(listing.item(1))
    qtbot.mouseClick(listing.viewport(), LEFT, pos=listing.box(row).center().toPoint())
    assert window.projects.scope.projects == {game.id} and names(window) == ["alpha"]
    row = listing.visualItemRect(listing.item(2))
    qtbot.mouseClick(listing.viewport(), LEFT, pos=listing.box(row).center().toPoint())
    assert window.projects.scope.projects == {game.id, tools.id}
    assert names(window) == ["alpha", "beta"]
    qtbot.mouseClick(listing.viewport(), LEFT, pos=listing.visualItemRect(listing.item(1)).center())
    assert names(window) == ["alpha"] and window.projects.scope.projects == {game.id}
    assert view.sidebar.scopes.filter_button.toolTip() == "Game"
    # commits and numbers are only about these
    assert {commit.root for commit in view.commits.rows() if hasattr(commit, "root")} == {alpha}
    window.show_history()
    history = window.history_view
    qtbot.waitUntil(lambda: not history.busy(), timeout=10000)
    assert {entry.repository for entry in entries(history)} == {alpha}
    assert history.scopes.filter_button.isChecked()
    window.projects.show(Scope())
    assert {entry.repository for entry in entries(history)} == {alpha, gamma}
    # the choice is still there after a start
    window.projects.show(Scope(projects=frozenset((game.id,))))
    window.writer.settle()
    assert Projects(SimpleHost(window.store)).scope.projects == {game.id}


class SimpleHost(QObject):
    def __init__(self, store):
        super().__init__()
        self.store = store


def test_the_popup_with_the_keyboard(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    game = window.projects.create("Game", roots=[str(teams[0].repo)])
    scopes_ = window.repo_view.sidebar.scopes
    scopes_.open()
    listing = scopes_.popup.list
    assert [listing.item(i).data(257)[0].id for i in range(listing.count())] == [ALL, game.id, NONE]
    qtbot.keyClick(listing, Qt.Key.Key_Down)
    qtbot.keyClick(listing, Qt.Key.Key_Space)
    qtbot.keyClick(listing, Qt.Key.Key_Down)
    qtbot.keyClick(listing, Qt.Key.Key_Space)
    assert window.projects.scope.projects == {game.id, NONE}
    qtbot.keyClick(listing, Qt.Key.Key_Home)
    qtbot.keyClick(listing, Qt.Key.Key_Return)
    assert not window.projects.scope and not scopes_.filter_button.isChecked()
    # Escape in the list goes back to everything too
    window.projects.show(Scope(favorites=True))
    view = window.repo_view
    assert view.end_filter() and not window.projects.scope and not view.end_filter()


def test_the_dialog_of_a_project(qtbot, start, teams, monkeypatch):  # noqa: F811
    window = start(teams)
    alpha, beta, _ = (str(team.repo) for team in teams)
    game = window.projects.create("Game", roots=[alpha])
    dialog = ProjectDialog(window)
    qtbot.addWidget(dialog)
    assert dialog.swatches.color == PALETTE[1] and not dialog.save_button.isEnabled()
    dialog.name.setText("game ")
    assert not dialog.save_button.isEnabled() and dialog.save_button.toolTip() == "Name in use"
    dialog.name.setText("Tools")
    assert dialog.save_button.isEnabled()
    dialog.search.setText("bet")
    assert [item.text(0) for item in dialog.list._items() if not item.isHidden()] == ["beta"]
    qtbot.keyClick(dialog.swatches, Qt.Key.Key_Right)
    assert dialog.swatches.color == PALETTE[2]
    swatches: Swatches = dialog.swatches
    qtbot.mouseClick(swatches, LEFT, pos=swatches._area(5).center().toPoint())
    assert swatches.color == PALETTE[5]

    def accepts(change):
        class Accepted(ProjectDialog):
            def exec(self):
                change(self)
                return self.DialogCode.Accepted

        monkeypatch.setattr(scopes, "ProjectDialog", Accepted)

    accepts(lambda dialog: dialog.name.setText("Tools"))
    edit_project(window, roots=[beta])
    tools = window.projects.named("tools")
    assert window.projects.members(tools.id) == [beta] and tools.color == PALETTE[1]
    # the delete button leaves the repositories, and the status bar brings the project back
    accepts(lambda dialog: dialog._delete())
    edit_project(window, game.id)
    view = window.repo_view
    assert not window.projects.named("Game") and view.status.label.text() == "Game deleted"
    assert len(window.saved_repos()) == 3
    view.status.action.click()
    assert window.projects.members(window.projects.named("Game").id) == [alpha]


def test_a_new_favorite_brings_its_commits(qtbot, start, teams):  # noqa: F811
    for team in teams:
        team.team_pushes(message=team.repo.name)
    window = start(teams)
    alpha, beta, _ = (str(team.repo) for team in teams)
    window.projects.set_favorite([alpha], True)
    window.projects.show(Scope(favorites=True))
    view = window.repo_view
    # the only one that is shown is chosen, and its line for all is not there
    window.projects.set_favorite([beta], True)
    view.list.setCurrentRow(0)
    window.projects.set_favorite([str(teams[2].repo)], True)
    assert view.chosen == []
    roots = {commit.root for commit in view.commits.rows() if hasattr(commit, "root")}
    assert roots == set(window.saved_repos())


def test_the_menu_puts_several_into_a_project(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    roots = [str(team.repo) for team in teams]
    game = window.projects.create("R&D", roots=roots[:1])
    menu = QMenu()
    scopes.add_project_entries(menu, window, roots[:2])
    more = menu.findChild(QMenu)
    entry = more.actions()[0]
    assert entry.text() == "R&&D"
    entry.trigger()
    assert window.projects.members(game.id) == sorted(roots[:2], key=roots.index, reverse=True)
    menu.actions()[0].trigger()
    assert all(map(window.projects.is_favorite, roots[:2]))


def test_a_removed_repository_comes_back_with_its_project(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    alpha = str(teams[0].repo)
    game = window.projects.create("Game", roots=[alpha])
    window.projects.set_favorite([alpha], True)
    view = window.repo_view
    click(qtbot, view, "alpha")
    qtbot.keyClick(view.list, Qt.Key.Key_Delete)
    assert "alpha" not in names(window) and not window.projects.is_favorite(alpha)
    view.status.action.click()
    settled(qtbot, window)
    assert window.projects.is_favorite(alpha) and window.projects.ids(alpha) == {game.id}


def test_groups_search_and_narrow_rows(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    alpha, beta, _ = (str(team.repo) for team in teams)
    window.projects.create("Backend", roots=[alpha])
    view = window.repo_view
    side = view.sidebar
    side.choose_group("project")
    assert listed(view) == [
        "All repositories",
        "Backend",
        "alpha",
        "No project",
        "beta",
        "gamma",
    ]
    qtbot.mouseClick(
        view.list.viewport(), LEFT, pos=view.list.visualItemRect(view.list.item(1)).center()
    )
    assert "alpha" not in listed(view)
    # letters begin a search, which looks into closed sections and finds projects too
    view.list.setFocus()
    qtbot.keyClicks(view.list, "b")
    assert side.search.isVisible() and side.search.text() == "b"
    side.search.setText("backend")
    side.search_now()
    assert names(window) == ["alpha"] and view.panel_header.note.text() == "1 of 3"
    qtbot.keyClick(side.search, Qt.Key.Key_Escape)
    assert names(window) == ["beta", "gamma"] and side.search.text() == ""
    window.set_compact_lists(True)
    rect = view.list.visualItemRect(view.list.item_of(beta))
    assert rect.height() == 28 and view.list.grab().width() > 0
    window.writer.settle()
    assert window.store.get("repo_list")["closed"] == ["project:1"]


def test_the_last_row_adds(qtbot, start, teams, monkeypatch):  # noqa: F811
    window = start(teams)
    view = window.repo_view
    row = view.add_button
    last = view.list.visualItemRect(view.list.item(view.list.count() - 1))
    assert row.isVisible() and row.y() == last.bottom() + 1 and not row.stuck
    # in a short window it stays at the bottom edge, and the last repository can be reached
    view.list.setMinimumHeight(0)
    view.list.setMaximumHeight(120)
    qtbot.waitUntil(lambda: row.stuck)
    assert row.geometry().bottom() == view.list.height() - 1
    view.list.scrollToBottom()
    last = view.list.visualItemRect(view.list.item(view.list.count() - 1))
    assert last.bottom() < row.y()


def test_tags_give_way(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    delegate = window.repo_view.list.itemDelegate()
    found = tuple(Project(i, f"Project {i}", PALETTE[i]) for i in range(1, 4))
    row = Row("x", "x", projects=found)
    whole = delegate.tags(row, 1000)
    assert [text for _, text, _ in whole] == ["Project 1", "Project 2", "Project 3"]
    some = delegate.tags(row, whole[0][2] + 40)
    assert [text for _, text, _ in some] == ["Project 1", "+2"]
    assert sum(wide + 4 for _, _, wide in some) <= whole[0][2] + 40 + 4
    assert delegate.tags(row, 30) == [] and delegate.tags(Row("x"), 300) == []
    point = QPoint(0, 0)
    assert window.repo_view.list._at(point)[1] is not None


def test_what_is_added_is_never_hidden(qtbot, start, teams, monkeypatch):  # noqa: F811
    window = start(teams[:1])
    alpha, beta, gamma = (str(team.repo) for team in teams)
    game = window.projects.create("Game", roots=[alpha])
    window.projects.show(Scope(projects=frozenset((game.id,))))
    view = window.repo_view
    # beside one project it belongs to this one
    view._take([teams[1].repo])
    assert window.projects.members(game.id) == [beta, alpha] and view.chosen == [beta]
    assert window.projects.scope.projects == {game.id}
    window.projects.show(Scope(favorites=True))
    view._take([teams[2].repo])
    assert not window.projects.scope and view.chosen == [gamma]
    settled(qtbot, window)

    def fail(*args):
        raise OSError("disk full")

    # a failure is not told as a full list
    window.store.forget(gamma)
    monkeypatch.setattr(window.store, "remember", fail)
    monkeypatch.setattr("flowcodr.window.QMessageBox.warning", lambda *args: None)
    view._take([teams[2].repo])
    assert "Limit" not in view.status.label.text()
