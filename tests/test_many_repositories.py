"""How much work many repositories make. A test here fails when something starts programs again
for repositories in which nothing happened."""

import subprocess
from collections import Counter

import pytest
from conftest import run
from test_repository_view import settled, start  # noqa: F401
from test_watcher import Source

from flowcodr.storage import path_key
from flowcodr.watcher import Watcher

COUNT = 12


@pytest.fixture
def programs(monkeypatch):
    """Every Git that is started, by its command."""
    started = Counter()
    real = subprocess.Popen.__init__

    def spy(self, command, *args, **options):
        # the options of Git itself come first
        words = iter(command[1:])
        name = next((w for w in words if not w.startswith("-") and "=" not in w), "")
        started[name] += 1
        return real(self, command, *args, **options)

    monkeypatch.setattr(subprocess.Popen, "__init__", spy)
    return started


@pytest.fixture
def source(monkeypatch):
    found = Source()
    monkeypatch.setattr("flowcodr.repos.Watcher", lambda: Watcher(found))
    return found


@pytest.fixture
def many(tmp_path):
    """Repositories whose address is on a server."""
    seed = tmp_path / "seed"
    seed.mkdir()
    run(seed, "init", "-q", "-b", "main")
    run(seed, "config", "user.name", "Ada")
    run(seed, "config", "user.email", "ada@example.invalid")
    (seed / "a.txt").write_text("1\n")
    run(seed, "add", ".")
    run(seed, "commit", "-qm", "Start")
    found = []
    for number in range(COUNT):
        run(tmp_path, "clone", "-q", str(seed), f"r{number}")
        root = tmp_path / f"r{number}"
        run(root, "remote", "set-url", "origin", f"https://git.example.invalid/r{number}")
        found.append(root)
    return found


@pytest.fixture
def answers(monkeypatch, many):
    """What the servers say, by the address."""
    tip = run(many[0], "rev-parse", "HEAD").decode().strip()
    found = {f"https://git.example.invalid/{root.name}": tip for root in many}
    asked = []

    def refs(self, url, *prefixes):
        asked.append(url)
        return {"refs/heads/main": found[url]}

    monkeypatch.setattr("flowcodr.wire.Wire.refs", refs)
    return found, asked


def again(qtbot, window):
    """Somebody comes back after a while."""
    window.repos._read_all = None
    for key, (state, _) in list(window._update_states.items()):
        window._update_states[key] = state, float("-inf")
    window.show_patches()
    window.show_repos()
    settled(qtbot, window)
    qtbot.waitUntil(lambda: not window.repos.busy())


def test_nothing_happened_so_nothing_is_started(qtbot, start, many, answers, source, programs):  # noqa: F811
    window = start(many)
    qtbot.waitUntil(lambda: not window.repos.busy())
    _, asked = answers
    assert len(asked) == COUNT and programs["ls-remote"] == programs["for-each-ref"] == 0
    # the first time every repository is read once: its files and its commits
    assert programs["status"] <= COUNT + 2 and programs["log"] <= COUNT + 2
    programs.clear()
    asked.clear()
    again(qtbot, window)
    assert len(asked) == COUNT, "every server is asked"
    assert not programs, f"programs for nothing: {dict(programs)}"


def test_only_the_repository_that_changed_is_read(qtbot, start, many, answers, source, programs):  # noqa: F811
    window = start(many)
    qtbot.waitUntil(lambda: not window.repos.busy())
    programs.clear()
    (many[3] / "a.txt").write_text("2\n")
    window.repos.watcher.moved(path_key(many[3]))
    again(qtbot, window)
    assert programs["status"] == 1 and sum(programs.values()) <= 2
    assert window.repos.look_of(many[3]).changed == 1


def test_a_check_by_hand_reads_everything(qtbot, start, many, answers, source, programs):  # noqa: F811
    window = start(many)
    qtbot.waitUntil(lambda: not window.repos.busy())
    programs.clear()
    window.repos.refresh(asked=True)
    qtbot.waitUntil(lambda: not window.repos.busy())
    assert programs["status"] == COUNT


def test_files_that_change_all_the_time_are_not_read_all_the_time(
    qtbot,
    start,  # noqa: F811
    many,
    answers,
    source,
    programs,
    monkeypatch,
):
    """A compiler writes thousands of files, and each of them counts as a change."""
    window = start(many)
    repos = window.repos
    qtbot.waitUntil(lambda: not repos.busy())
    programs.clear()

    def looked() -> int:
        repos.watcher.moved(path_key(many[0]))
        repos.watch()
        qtbot.waitUntil(lambda: repos._watching is None and not repos.busy())
        return programs["status"]

    assert looked() == 0 and looked() == 0
    monkeypatch.setattr("flowcodr.repos.CALM", 0.0)
    assert looked() == 1
    # a commit is shown at once, however busy the folder is
    monkeypatch.setattr("flowcodr.repos.CALM", 1000.0)
    run(many[0], "config", "user.email", "ada@example.invalid")
    run(many[0], "-c", "user.name=Ada", "commit", "-q", "--allow-empty", "-m", "More")
    assert looked() == 2


def test_an_answer_that_did_not_change_is_not_worked_out_again(engine, many, answers, programs):
    """Behind by some commits, which stays so until somebody pulls."""
    from flowcodr.updates import check

    root, seed = many[0], many[0].parent / "seed"
    (seed / "a.txt").write_text("2\n")
    run(seed, "commit", "-qam", "News")
    # the commits are here already, as after a fetch of another program
    run(root, "fetch", "-q", str(seed), "main:refs/remotes/origin/main")
    found, _ = answers
    found["https://git.example.invalid/r0"] = run(seed, "rev-parse", "HEAD").decode().strip()
    first = check(engine, root)
    assert (first.status, first.behind) == ("behind", 1)
    assert [c.subject for c in first.commits] == ["News"] and first.commits[0].email
    programs.clear()
    second = check(engine, root, before=first)
    assert second == first and not programs
    # without the last answer it has to be found out
    assert check(engine, root).behind == 1 and sum(programs.values()) >= 1


def test_git_is_asked_when_the_line_is_not_enough(engine, many, monkeypatch, programs):
    """An address with SSH, a proxy, or a server with a sign-in of its own kind."""
    from flowcodr.updates import check
    from flowcodr.wire import Unfit

    def refuse(self, url, *prefixes):
        raise Unfit("address")

    monkeypatch.setattr("flowcodr.wire.Wire.refs", refuse)
    root = many[0]
    run(root, "remote", "set-url", "origin", str(root.parent / "seed"))
    state = check(engine, root, everything=True)
    assert state.status == "current" and programs["ls-remote"] == 1
    assert "refs/heads/main" in state.refs


def test_the_next_start_needs_only_the_status(qtbot, start, many, answers, source, programs):  # noqa: F811
    window = start(many)
    qtbot.waitUntil(lambda: not window.repos.busy())
    repos, kept = window.repos, {}
    kept.update(repos._looks)
    repos._looks.clear()
    programs.clear()
    repos.look(many)
    qtbot.waitUntil(lambda: len(repos._looks) == COUNT and not repos.busy())
    assert programs["log"] == 0 and programs["status"] == COUNT
    assert all(repos._looks[key].commits == before.commits for key, before in kept.items())


def test_the_rest_is_read_quietly_and_a_wish_comes_first(
    qtbot,
    start,  # noqa: F811
    many,
    answers,
    source,
    monkeypatch,
):
    window = start(many)
    qtbot.waitUntil(lambda: not window.repos.busy())
    repos, begun, lanes, real = window.repos, [], [], window.repos._look_at
    monkeypatch.setattr("flowcodr.repos.FIRST", 4)
    monkeypatch.setattr("flowcodr.repos.LOOK_LANES", 3)
    monkeypatch.setattr("flowcodr.repos.QUIET_LANES", 1)

    def look_at(key, root):
        begun.append(root)
        real(key, root)
        lanes.append(len(repos._looking))

    monkeypatch.setattr(repos, "_look_at", look_at)
    repos._hurry = 0
    repos.look(many)
    # somebody opens the last one meanwhile
    repos.look(many[-1:])
    qtbot.waitUntil(lambda: not repos.busy())
    assert len(begun) == COUNT and begun.index(str(many[-1])) <= 3
    assert max(lanes) == 3 and set(lanes[6:]) == {1}
    # by hand everything is read as fast as it goes
    lanes.clear()
    repos.refresh(asked=True)
    qtbot.waitUntil(lambda: not repos.busy())
    assert lanes.count(3) >= COUNT - 3
