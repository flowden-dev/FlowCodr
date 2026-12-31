import zipfile
from types import SimpleNamespace

import pytest
from conftest import run
from PySide6.QtCore import Qt
from test_tabs import diff, new_repo, open_window

from flowcodr.engine import named_after
from flowcodr.storage import Store


def with_server(folder, repo):
    bare = folder / f"{repo.name}.git"
    run(folder, "init", "-q", "--bare", str(bare))
    run(repo, "remote", "add", "origin", str(bare))
    run(repo, "push", "-qu", "origin", "HEAD")


@pytest.fixture
def bundle(tmp_path):
    (tmp_path / "no-hooks").mkdir()
    body = "// {}\nint main() {{\n    return {};\n}}\n"
    repos, patches = {}, {}
    for name in ("maps", "player", "editor"):
        repo = new_repo(tmp_path, name, body.format(name, 1))
        with_server(tmp_path, repo)
        repos[name] = repo
        patches[name] = diff(repo, {"main.cpp": body.format(name, 2)})
    (repos["player"] / "main.cpp").write_text(body.format("player", 7))
    run(repos["player"], "commit", "-qam", "Seven")
    run(repos["player"], "push", "-q")
    archive = tmp_path / "rework.zip"
    with zipfile.ZipFile(archive, "w") as target:
        for name, data in patches.items():
            target.writestr(f"{name}.patch", data)
    store = Store(tmp_path / "prefs")
    store.remember(repos["player"])
    store.remember(repos["editor"])
    return SimpleNamespace(archive=archive, store=store, **repos)


@pytest.fixture
def window(qtbot, bundle):
    window = open_window(qtbot, bundle.store, bundle.archive)
    for key in ("commit_after_apply", "push_after_commit", "close_after_apply"):
        window.set_option(key, True)
    qtbot.waitUntil(lambda: window.idle() and window.tab_count() == 3, timeout=20000)
    return window


def tab_of(window, name):
    return next(tab for tab in window.tabs() if tab.title() == f"{name}.patch")


def add(qtbot, window, tab, repo, monkeypatch):
    window.select_tab(tab)
    monkeypatch.setattr("flowcodr.review.QFileDialog.getExistingDirectory", lambda *a: str(repo))
    qtbot.mouseClick(tab.add_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(window.idle, timeout=20000)


def push(qtbot, window, tab):
    tab.commit_panel.editor.setPlainText("Return two")
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab not in window.tabs() and window.idle(), timeout=20000)


def test_a_push_is_confirmed_and_the_next_fitting_patch_shown(qtbot, bundle, window, monkeypatch):
    maps = tab_of(window, "maps")
    add(qtbot, window, maps, bundle.maps, monkeypatch)
    assert maps.review is not None
    push(qtbot, window, maps)
    assert run(bundle.maps, "rev-parse", "HEAD") == run(bundle.maps, "rev-parse", "@{u}")
    editor = tab_of(window, "editor")
    assert window.current_tab() is editor
    assert editor.status_label.text() == "Matches editor on master, 1 file to review"
    assert editor.status.result.isVisible()
    assert editor.status.result.text() == "maps pushed"
    assert "origin/master" in editor.status.result.toolTip()

    push(qtbot, window, editor)
    player = window.current_tab()
    assert player.title() == "player.patch"
    assert player.status_label.text() == "Does not match player"
    assert player.status.action.text().strip() == "Copy for Claude"
    assert player.status.result.text() == "editor pushed"


def test_the_confirmation_ends_with_the_next_apply(qtbot, bundle, window, monkeypatch):
    maps = tab_of(window, "maps")
    add(qtbot, window, maps, bundle.maps, monkeypatch)
    push(qtbot, window, maps)
    window.set_option("commit_after_apply", False)
    editor = window.current_tab()
    editor.ack.setChecked(True)
    editor.apply()
    qtbot.waitUntil(lambda: editor._applied and window.idle(), timeout=20000)
    assert [tab.status.result.text() for tab in window.tabs()] == ["", ""]


def test_all_patches_at_once_are_confirmed(qtbot, bundle, window, monkeypatch):
    maps, editor = tab_of(window, "maps"), tab_of(window, "editor")
    add(qtbot, window, maps, bundle.maps, monkeypatch)
    for tab in (maps, editor):
        tab.commit_panel.editor.setPlainText("Return two")
        tab.ack.setChecked(True)
    window.apply_all()
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=20000)
    result = window.current_tab().status.result
    assert result.text() == "2 patches pushed"
    assert len(result.toolTip().splitlines()) == 2


def test_a_patch_names_its_repository_when_it_does_not_fit(window):
    player = tab_of(window, "player")
    assert player.target().endswith("player")
    assert player.status_label.text() == "Does not match player"


def test_adding_a_repository_checks_the_waiting_patches(qtbot, bundle, window, monkeypatch):
    maps, player = tab_of(window, "maps"), tab_of(window, "player")
    add(qtbot, window, player, bundle.maps, monkeypatch)
    qtbot.waitUntil(lambda: maps.review is not None and window.idle(), timeout=20000)
    assert maps.target().endswith("maps")


def test_a_waiting_patch_follows_the_one_before_it(qtbot, bundle, window, monkeypatch):
    maps = tab_of(window, "maps")
    assert maps.status_label.text() == "No matching repository, waiting for editor.patch"
    window.close_tab(tab_of(window, "editor"))
    assert maps.status_label.text() == "No matching repository"
    assert maps.status.action.text().strip() == "Copy for Claude"


def test_a_closed_unfinished_patch_leaves_no_confirmation(window):
    window.close_tab(tab_of(window, "editor"))
    assert not any(tab.status.result.text() for tab in window.tabs())


def test_the_order_of_the_repository_buttons(window):
    tab = window.current_tab()
    buttons = sorted(tab.repo_buttons, key=lambda button: button.x())
    assert [button.accessibleName() for button in buttons] == [
        "Add a repository",
        "Open the repository folder",
        "Check again",
        "Scan all repositories",
    ]


def test_the_rail_has_the_menu_on_top_and_the_history_below(window):
    menu, panel, repos, patches, builds, history, settings = window.rail_buttons
    names = [button.accessibleName() for button in window.rail_buttons]
    assert names[:5] == ["Menu", "Hide side panel", "Repositories", "Patches", "Builds"]
    assert names[5:] == ["History", "Settings"]
    assert menu.y() < panel.y() < window.rail_tools.y() < repos.y()
    assert repos.y() < patches.y() < builds.y() < history.y() < settings.y()
    entries = [action.text() for action in window.menu_button.menu().actions()]
    assert "Open patches or ZIP…" in entries
    assert "Reset layout" in entries
    # what has a button is not in the menu again
    assert not {"Settings…", "Settings", "History", "Next change", "Undo apply"} & set(entries)


@pytest.mark.parametrize(
    ("patch", "folder", "same"),
    [
        ("app.patch", "app", True),
        ("01-app.patch", "App", True),
        ("2048.patch", "2048", True),
        ("app-2.patch", "app", True),
        ("03_app-v1.4.0.patch", "app", True),
        ("app-2.patch", "app-2", True),
        ("app-tools.patch", "app", False),
        ("fix.patch", "app", False),
    ],
)
def test_named_after(tmp_path, patch, folder, same):
    assert named_after(SimpleNamespace(name=patch), tmp_path / folder) is same
