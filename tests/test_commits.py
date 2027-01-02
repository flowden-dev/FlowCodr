import os
import time
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import run
from test_update_flow import Team, text

from flowcodr import commits
from flowcodr.commits import Seen, address_of, comparison, details, look, parse_changes
from flowcodr.looks import Looks
from flowcodr.patch import PatchError
from flowcodr.updates import check


@pytest.fixture
def team(tmp_path):
    team = Team(tmp_path)
    run(team.mate, "config", "user.name", "Mara Lind")
    run(team.mate, "config", "user.email", "mara@example.invalid")
    return team


def subjects(found):
    return [commit.subject for commit in found.commits]


def test_a_repository_on_this_computer(engine, team):
    found = look(engine, str(team.repo))
    assert (found.branch, found.upstream, found.ahead, found.behind) == (
        "main",
        "origin/main",
        0,
        0,
    )
    assert subjects(found) == ["Start"] and not found.more and not found.problem
    commit = found.commits[0]
    assert (commit.author, commit.email) == ("Someone", "someone@example.invalid")
    assert not (commit.incoming or commit.outgoing or commit.new or commit.parents)
    (team.repo / "main.txt").write_text("edited")
    (team.repo / "a file ü.txt").write_text("new")
    found = look(engine, str(team.repo))
    assert found.changed == 2 and set(found.names) == {"main.txt", "a file ü.txt"}


def test_commits_of_the_server_that_are_not_here(engine, team):
    team.team_pushes(message="Speed up the list")
    before = look(engine, str(team.repo))
    assert subjects(before) == ["Start"]
    state = check(engine, team.repo)
    found = look(engine, str(team.repo), state.tip, before=before)
    assert subjects(found) == ["Speed up the list", "Start"]
    assert [c.incoming for c in found.commits] == [True, False]
    assert found.commits[0].author == "Mara Lind" and found.commits[0].new
    # nothing was moved for that
    assert team.subjects() == ["Start"]
    team.user_commits()
    found = look(engine, str(team.repo), state.tip)
    marks = {c.subject: (c.incoming, c.outgoing) for c in found.commits}
    assert marks == {
        "Own": (False, True),
        "Speed up the list": (True, False),
        "Start": (False, False),
    }


def test_nothing_is_read_twice(engine, team, monkeypatch):
    first = look(engine, str(team.repo))
    asked, real = [], engine.git.run

    def counted(place, *args, **options):
        asked.append(args[0])
        return real(place, *args, **options)

    monkeypatch.setattr(engine.git, "run", counted)
    second = look(engine, str(team.repo), before=first)
    assert asked == ["status"] and second.commits is first.commits
    team.user_commits()
    asked.clear()
    assert subjects(look(engine, str(team.repo), before=second)) == ["Own", "Start"]
    assert asked == ["status", "rev-list", "log"]


def test_what_is_new_since_the_last_look(engine, team):
    first = look(engine, str(team.repo))
    seen = commits.seen_now(first)
    team.team_pushes(message="From Mara")
    run(team.repo, "pull", "-q", "--ff-only")
    team.user_commits()
    found = look(engine, str(team.repo), seen=seen)
    # the own commit is no news
    assert {c.subject: c.new for c in found.commits} == {
        "Own": False,
        "From Mara": True,
        "Start": False,
    }
    # after the branch was written anew only the time counts
    gone = Seen(("1" * 40,), time.time() + 60)
    assert not any(c.new for c in look(engine, str(team.repo), seen=gone).commits)
    gone = Seen(("1" * 40,), 5.0)
    assert [c.subject for c in look(engine, str(team.repo), seen=gone).commits if c.new] == [
        "From Mara"
    ]


def test_special_repositories(engine, tmp_path, repo):
    gone = look(engine, str(tmp_path / "gone"))
    assert gone.missing and gone.problem == "The folder no longer exists."
    plain = tmp_path / "plain"
    plain.mkdir()
    assert look(engine, str(plain)).problem == "This is no Git repository any more."
    empty = tmp_path / "empty"
    empty.mkdir()
    run(empty, "init", "-q", "-b", "main")
    found = look(engine, str(empty))
    assert not found.problem and found.branch == "main" and not found.commits and not found.head
    run(repo, "checkout", "-q", "--detach")
    found = look(engine, str(repo))
    assert not found.branch and len(found.commits) == 1


def test_a_worktree_has_a_mark_too(engine, repo, tmp_path):
    other = tmp_path / "second tree"
    run(repo, "worktree", "add", "-q", "-b", "side", str(other))
    found = look(engine, str(other))
    assert found.branch == "side" and found.mark and any(found.mark)
    before = found.mark
    (other / "x.txt").write_text("x")
    run(other, "add", ".")
    run(other, "commit", "-qm", "Side")
    assert commits.mark_of(other, "side", "") != before


def test_older_commits(engine, repo):
    for i in range(5):
        run(repo, "commit", "-q", "--allow-empty", "-m", f"Number {i}")
    found = look(engine, str(repo), count=3)
    assert subjects(found) == ["Number 4", "Number 3", "Number 2"] and found.more
    more = look(engine, str(repo), count=50, before=found)
    assert len(more.commits) == 6 and not more.more


def test_the_details_of_a_commit(engine, repo):
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 2;\n}\n")
    (repo / "new ü.txt").write_text("one\ntwo\n")
    (repo / "picture.png").write_bytes(b"\x89PNG\0\1")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "Return two\n\nThe old value was wrong.\n\n- one\n- two")
    found = details(engine, look(engine, str(repo)).commits[0])
    assert found.body == "Return two\n\nThe old value was wrong.\n\n- one\n- two"
    assert found.committer == "Test" and not found.address
    files = {file.path: (file.kind, file.counts, file.binary) for file in found.files}
    assert files == {
        "hello.cpp": ("Modified", (1, 1), False),
        "new ü.txt": ("Added", (0, 2), False),
        "picture.png": ("Added", None, True),
    }
    work = comparison(engine, found.commit, found.files[0])
    assert (work.before.content, work.after.content) == (
        b"int main() {\n    return 1;\n}\n",
        b"int main() {\n    return 2;\n}\n",
    )
    first = details(engine, look(engine, str(repo)).commits[1])
    assert [file.kind for file in first.files] == ["Added"]
    assert comparison(engine, first.commit, first.files[0]).before.content is None


def test_moved_and_deleted_files(engine, repo):
    (repo / "gone.txt").write_text("x\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "one")
    (repo / "deep").mkdir()
    run(repo, "mv", "hello.cpp", "deep/start.cpp")
    run(repo, "rm", "-q", "gone.txt")
    run(repo, "commit", "-qm", "two")
    found = details(engine, look(engine, str(repo)).commits[0])
    assert {(f.kind, f.old_path, f.path) for f in found.files} == {
        ("Renamed", "hello.cpp", "deep/start.cpp"),
        ("Deleted", "gone.txt", "gone.txt"),
    }


def test_a_merge_shows_what_it_brought(engine, repo):
    main = run(repo, "symbolic-ref", "--short", "HEAD").decode().strip()
    run(repo, "checkout", "-qb", "side")
    (repo / "side.txt").write_text("side\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "Side")
    run(repo, "checkout", "-q", main)
    run(repo, "commit", "-q", "--allow-empty", "-m", "Main")
    run(repo, "merge", "-q", "--no-ff", "-m", "Merge side", "side")
    found = look(engine, str(repo))
    merge = next(c for c in found.commits if c.subject == "Merge side")
    assert len(merge.parents) == 2
    assert [file.path for file in details(engine, merge).files] == ["side.txt"]


def test_the_oldest_commit_of_a_shallow_clone(engine, team, tmp_path):
    team.team_pushes()
    shallow = tmp_path / "shallow"
    run(tmp_path, "clone", "-q", "--depth", "1", team.server.as_uri(), str(shallow))
    found = look(engine, str(shallow))
    assert subjects(found) == ["Teamwork"]
    # Git takes it for the first commit
    assert {file.path for file in details(engine, found.commits[0]).files} == {
        "main.txt",
        "other.txt",
    }


def test_changes_of_git_are_read():
    a, b = "a" * 40, "b" * 40
    data = (
        f":100644 100644 {a} {b} M\0one.py\0:100644 100644 {a} {a} R100\0old.py\0new.py\0"
        f":160000 160000 {a} {b} M\0library\0"
        "3\t1\tone.py\0000\t0\t\0old.py\0new.py\0001\t1\tlibrary\0"
    ).encode()
    one, moved, library = parse_changes(data)
    assert (one.path, one.counts) == ("one.py", (1, 3))
    assert (moved.old_path, moved.path, moved.kind, moved.counts) == (
        "old.py",
        "new.py",
        "Renamed",
        (0, 0),
    )
    assert library.link and not library.binary
    assert parse_changes(b"") == ()


@pytest.mark.parametrize(
    ("url", "page"),
    [
        (
            "https://github.com/flowden-dev/FlowCodr.git",
            "https://github.com/flowden-dev/FlowCodr/commit/abc",
        ),
        ("https://name:" + "word" + "@github.com/a/b", "https://github.com/a/b/commit/abc"),
        ("git@github.com:a/b.git", "https://github.com/a/b/commit/abc"),
        ("ssh://git@github.com:22/a/b.git", "https://github.com/a/b/commit/abc"),
        ("git@gitlab.com:group/sub/b.git", "https://gitlab.com/group/sub/b/-/commit/abc"),
        ("https://bitbucket.org/a/b/", "https://bitbucket.org/a/b/commits/abc"),
        ("https://git.company.example/a/b.git", ""),
        ("C:/servers/b.git", ""),
        ("file:///srv/b.git", ""),
        ("https://github.com.evil.example/a/b", ""),
        ("https://github.com/../b", ""),
    ],
)
def test_the_page_of_a_commit(url, page):
    assert address_of(f"remote.origin.url {url}\n", "abc") == page


def test_origin_wins():
    remotes = "remote.fork.url git@github.com:me/b.git\nremote.origin.url git@github.com:a/b.git"
    assert address_of(remotes, "abc") == "https://github.com/a/b/commit/abc"


def test_the_server_that_has_the_commits(engine, team):
    page = "https://github.com/a/b"
    run(team.repo, "config", "remote.origin.url", "https://github.com/a/b.git")
    run(team.repo, "remote", "add", "backup", "https://example.org/b.git")
    found = look(engine, str(team.repo))
    assert (found.page, found.server) == (page, page)
    # nobody knows whether the commits of a branch without an upstream are there
    run(team.repo, "switch", "-c", "idea")
    found = look(engine, str(team.repo))
    assert (found.page, found.server) == (page, "")
    # another server has them
    run(team.repo, "update-ref", "refs/remotes/backup/idea", "HEAD")
    run(team.repo, "branch", "--set-upstream-to=backup/idea")
    found = look(engine, str(team.repo))
    assert found.upstream == "backup/idea"
    assert (found.page, found.server) == (page, "")


def test_a_pull_checks_first(engine, team):
    state, updated = commits.pull(engine, str(team.repo), None, True)
    assert state.status == "current" and updated is None
    team.team_pushes(message="One")
    old = check(engine, team.repo)
    team.team_pushes(message="Two")
    # an old answer is asked again, so both arrive
    state, updated = commits.pull(engine, str(team.repo), old, False)
    assert updated.commits == 2 and team.subjects() == ["Two", "One", "Start"]


def test_a_pull_never_replaces_local_work(engine, team):
    team.team_pushes({3: "theirs"}, file="main.txt")
    (team.repo / "main.txt").write_text(text({9: "mine"}))
    with pytest.raises(PatchError, match="blocked by local changes: main.txt"):
        commits.pull(engine, str(team.repo), None, True)
    assert team.subjects() == ["Start"] and "mine" in (team.repo / "main.txt").read_text()


def test_repositories_in_folders(engine, tmp_path, repo):
    places = tmp_path / "projects"
    for name in ("one", "group/two", "group/deep/er/far", "node_modules/bad", ".hidden/bad"):
        folder = places / name
        folder.mkdir(parents=True)
        run(folder, "init", "-q")
    (places / "plain").mkdir()
    found = commits.repositories_in(engine, places)
    assert [place.relative_to(places).as_posix() for place in found] == ["group/two", "one"]
    inside = repo / "src"
    inside.mkdir()
    assert commits.repositories_in(engine, inside) == (repo.resolve(),)
    assert commits.repositories_in(engine, places / "plain") == ()


@pytest.mark.skipif(os.name == "nt", reason="Needs folders that cannot be read")
def test_folders_that_cannot_be_read(tmp_path):
    assert commits._folders(tmp_path / "nowhere") == []
    assert commits.git_folder(Path("/nowhere")) is None


# between two starts


def counted(monkeypatch, engine) -> list[str]:
    asked, real = [], engine.git.run

    def run_(cwd, *args, **options):
        asked.append(args[0])
        return real(cwd, *args, **options)

    monkeypatch.setattr(engine.git, "run", run_)
    return asked


def test_only_the_status_is_asked_for_at_the_next_start(engine, team, tmp_path, monkeypatch):
    kept, root = Looks(tmp_path / "looks"), str(team.repo)
    assert kept.read(root) is None
    first = look(engine, root)
    kept.write(first)
    asked = counted(monkeypatch, engine)
    # everything that was there is seen by now
    seen = Seen((first.head,), 1.0)
    found = look(engine, root, seen=seen, before=kept.read(root))
    assert asked == ["status"] and found.commits == first.commits and found.branch == first.branch
    # a new commit is read again, and is new
    (team.repo / "x.txt").write_text("x")
    run(team.repo, "add", ".")
    run(team.repo, "-c", "user.email=b@b", "commit", "-qm", "Later")
    later = look(engine, root, seen=seen, before=kept.read(root))
    assert subjects(later)[0] == "Later" and "log" in asked
    kept.write(later)
    kept.forget([root])
    assert kept.read(root) is None and list((tmp_path / "looks").iterdir()) == []


def test_marks_of_new_commits_end_when_they_are_seen(engine, team, tmp_path):
    kept, root = Looks(tmp_path / "looks"), str(team.repo)
    old = look(engine, root)
    team.team_pushes({1: "x"})
    run(team.repo, "pull", "-q")
    fresh = look(engine, root, seen=Seen((old.head,), 1.0))
    assert [c.new for c in fresh.commits][:2] == [True, False]
    kept.write(fresh)
    again = look(engine, root, seen=Seen((fresh.head,), 2.0), before=kept.read(root))
    assert not any(c.new for c in again.commits)
    # and stay while nobody has looked
    same = look(engine, root, seen=Seen((old.head,), 1.0), before=kept.read(root))
    assert same.commits == fresh.commits


@pytest.mark.parametrize(
    "content", ["", "{}", "[1]", '{"version": 0}', '{"version": 1, "root": 5}']
)
def test_a_damaged_memory_is_read_again(engine, team, tmp_path, content):
    kept, root = Looks(tmp_path / "looks"), str(team.repo)
    kept.write(look(engine, root))
    (place,) = (tmp_path / "looks").iterdir()
    place.write_text(content)
    assert kept.read(root) is None


def test_what_is_not_kept(engine, team, tmp_path, monkeypatch):
    kept, root = Looks(tmp_path / "looks"), str(team.repo)
    kept.write(look(engine, str(tmp_path / "gone")))
    kept.write(look(engine, root, count=3))
    assert not (tmp_path / "looks").exists()

    def full(*_, **__):
        raise OSError("disk full")

    monkeypatch.setattr("flowcodr.looks.os.replace", full)
    kept.write(look(engine, root))
    assert list((tmp_path / "looks").iterdir()) == []


def test_a_commit_takes_one_program(engine, repo, monkeypatch):
    """Windows needs longer to start Git than Git needs for its answer."""
    run(repo, "remote", "add", "origin", "https://github.com/harbor/hub.git")
    commit = look(engine, str(repo)).commits[0]
    started = []
    real = engine.git.run
    monkeypatch.setattr(engine.git, "run", lambda *a, **k: started.append(a) or real(*a, **k))
    found = details(engine, commit)
    assert len(started) == 1 and found.files
    assert found.address == f"https://github.com/harbor/hub/commit/{commit.oid}"
    # settings that only Git can read
    with (repo / ".git/config").open("a") as file:
        file.write("[include]\n\tpath = more\n")
    assert details(engine, commit).address == found.address and len(started) == 3


def test_a_commit_without_its_parent_says_so(engine, repo):
    run(repo, "commit", "-q", "--allow-empty", "-m", "Second")
    first = look(engine, str(repo)).commits[1]
    with pytest.raises(PatchError, match="not on this computer"):
        details(engine, replace(first, parents=("a" * 40,)))
