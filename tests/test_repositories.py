"""Many repositories: the limit, what comes first and what is shown."""

from types import SimpleNamespace

from conftest import run
from test_ui import make_window, ready

from flowcodr.storage import Store


def clone(source, target):
    run(source.parent, "clone", "-q", str(source), str(target))
    return target


def other(tmp_path, name, files=("other.txt",)):
    folder = tmp_path / name
    folder.mkdir()
    run(folder, "init", "-q")
    run(folder, "config", "user.name", "Test")
    run(folder, "config", "user.email", "test@example.invalid")
    run(folder, "config", "commit.gpgSign", "false")
    for file in files:
        (folder / file).write_text("something else\n")
    run(folder, "add", ".")
    run(folder, "commit", "-qm", "base")
    return folder


def test_the_most_relevant_ones_come_first(tmp_path, repo, engine, patch):
    fits, applied = clone(repo, tmp_path / "fits"), clone(repo, tmp_path / "applied")
    (applied / "hello.cpp").write_bytes(b"int main() {\n    return 2;\n}\n")
    files = other(tmp_path, "has-the-file", ("hello.cpp",))
    named = other(tmp_path, "hello")
    recent, older = other(tmp_path, "zebra"), other(tmp_path, "ant")
    gone = tmp_path / "gone"
    given = [gone, recent, older, named, files, applied, fits]
    found = engine.detect([str(folder) for folder in given], patch)
    assert [c.root.name for c in found] == [
        "fits",
        "applied",
        "hello",
        "has-the-file",
        "zebra",
        "ant",
        "gone",
    ]
    assert [c.status for c in found[:3]] == ["ready", "applied", "conflict"]
    assert found[-1].status == "blocked"


def test_there_is_room_for_many(tmp_path, monkeypatch):
    monkeypatch.setattr("flowcodr.storage.MAX_REPOSITORIES", 60)
    store = Store(tmp_path / "prefs")
    places = [tmp_path / f"r{i}" for i in range(58)]
    assert store.remember(*places) == []
    # the last one that was added is the first of the list
    assert store.repos()[0].endswith("r57") and store.repos()[-1].endswith("r0")
    more = [tmp_path / name for name in ("a", "r3", "b", "c")]
    assert store.remember(*more) == [tmp_path / "c"]
    assert len(store.repos()) == 60 and store.is_saved(tmp_path / "b")
    assert not store.is_saved(tmp_path / "c")
    # one that is on the list can always be used again, and nothing is dropped for another one
    store.used(tmp_path / "r5")
    store.used(tmp_path / "c")
    assert store.repos()[0].endswith("r5") and len(store.repos()) == 60


def test_a_full_list_is_explained(qtbot, tmp_path, repo, patch, monkeypatch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    for name in ("storage", "window"):
        monkeypatch.setattr(f"flowcodr.{name}.MAX_REPOSITORIES", 1)
    assert not window.remember_repo(tmp_path / "more")
    assert tab.status.label.text() == "Limit of 1 repositories reached"
    assert window.saved_repos() == [str(repo)]
    tab.status.action.click()
    assert window.shows_repos()


def test_more_than_the_blocks(qtbot, tmp_path, repo, patch):
    more = [other(tmp_path, f"repo-{i:02}") for i in range(23)]
    window = make_window(qtbot, tmp_path, repo, patch, more)
    tab = ready(qtbot, window)
    tab.detect()
    qtbot.waitUntil(lambda: not tab.busy() and window.idle(), timeout=20000)
    strip = tab.scan_strip
    assert len(strip.results) == 24 and len(strip.cells) == 20 and strip.rest() == 4
    assert strip.cells[0][0] == str(repo) and strip.selected == str(repo)
    # the last used ones follow
    assert [cell[1] for cell in strip.cells[1:4]] == ["repo-22", "repo-21", "repo-20"]
    assert tab.repos.count() == 24
    tab.forget_repos([str(more[-1]), str(more[0])])
    assert len(strip.results) == 22 and strip.rest() == 2
    assert SimpleNamespace(name=strip.cells[1][1]).name == "repo-21"
