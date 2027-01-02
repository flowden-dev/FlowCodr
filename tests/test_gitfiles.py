"""What is read from the files of Git has to be what Git itself says, or nothing at all."""

import subprocess

import pytest
from conftest import run

from flowcodr import gitfiles
from flowcodr.gitfiles import parsed, standing


def git(root, *args) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture
def clone(repo, tmp_path):
    """A clone with an upstream."""
    branch = git(repo, "branch", "--show-current")
    run(tmp_path, "clone", "-q", str(repo), "clone")
    return tmp_path / "clone", branch


def same_as_git(root):
    found = standing(root)
    assert found.branch == git(root, "branch", "--show-current")
    assert found.head == git(root, "rev-parse", "HEAD")
    assert found.upstream.short == git(root, "rev-parse", "--abbrev-ref", "@{upstream}")
    assert found.upstream.tracking == git(root, "rev-parse", "--symbolic-full-name", "@{upstream}")
    assert found.upstream.url == git(root, "config", "remote.origin.url")
    return found


def test_a_branch_with_its_server(clone):
    root, branch = clone
    found = same_as_git(root)
    assert found.upstream.remote == "origin" and found.upstream.ref == f"refs/heads/{branch}"
    # packed refs are read too, and a loose one goes before them
    run(root, "pack-refs", "--all")
    same_as_git(root)
    (root / "more.txt").write_text("x")
    run(root, "add", ".")
    run(root, "commit", "-qm", "More")
    same_as_git(root)


def test_another_name_on_the_server(clone):
    root, branch = clone
    run(root, "checkout", "-q", "-b", "feature/long name".replace(" ", "-"))
    assert standing(root).upstream is None
    run(root, "branch", "-u", f"origin/{branch}")
    assert same_as_git(root).upstream.ref == f"refs/heads/{branch}"


def test_a_worktree_and_a_submodule_have_their_data_elsewhere(clone, tmp_path):
    root, branch = clone
    run(root, "worktree", "add", "-q", "-b", "side", str(tmp_path / "side"), f"origin/{branch}")
    run(tmp_path / "side", "branch", "-u", f"origin/{branch}")
    same_as_git(tmp_path / "side")
    assert gitfiles.head_of(tmp_path / "side") == git(root, "rev-parse", "side")


@pytest.mark.parametrize(
    "change",
    (
        ("checkout", "-q", "--detach"),
        ("config", "include.path", "../other"),
        ("config", "extensions.worktreeConfig", "true"),
        ("config", "--unset", "remote.origin.url"),
        ("config", "--unset", "remote.origin.fetch"),
    ),
)
def test_what_is_unusual_is_left_to_git(clone, change):
    root, _ = clone
    run(root, *change)
    assert standing(root) is None


def test_no_repository_and_no_commit(tmp_path):
    assert standing(tmp_path) is None and gitfiles.head_of(tmp_path) == ""
    run(tmp_path, "init", "-q")
    assert standing(tmp_path) is None and gitfiles.head_of(tmp_path) == ""
    (tmp_path / ".git" / "HEAD").unlink()
    assert standing(tmp_path) is None and gitfiles.head_of(tmp_path) == ""


def test_a_ref_that_points_to_another_one(clone):
    root, branch = clone
    folder = gitfiles.git_folder(root)
    assert gitfiles.resolved(folder, "refs/remotes/origin/HEAD") == git(root, "rev-parse", "HEAD")
    assert gitfiles.resolved(folder, "refs/heads/nothing") == ""
    (folder / "refs/heads/broken").write_text("no commit")
    assert gitfiles.resolved(folder, "refs/heads/broken") == ""


def test_settings_are_read_like_git_does(tmp_path):
    text = r"""
# a remark
[core]
	bare = false ; why
	autocrlf
[Remote "or\"ig\\in"] url = "C:\\some place\\x" # here
	fetch = +refs/heads/*:refs/remotes/o/*
	fetch = +refs/tags/*:refs/tags/*
[branch.main]
	remote = "  spaces  "  ; the quotes keep them
	description = one\ttwo\nthree
"""
    file = tmp_path / "config"
    file.write_text(text)
    found = parsed(text)
    listed = subprocess.run(
        ["git", "config", "-f", str(file), "--list", "-z"], capture_output=True, check=True
    ).stdout.decode()
    wanted = {}
    for row in filter(None, listed.split("\0")):
        name, sign, value = row.partition("\n")
        section, _, rest = name.partition(".")
        part, _, key = rest.rpartition(".")
        wanted.setdefault((section, part, key), []).append(value if sign else "true")
    assert {key: list(values) for key, values in found.items()} == wanted


@pytest.mark.parametrize(
    "text",
    (
        "[core",
        "key = without section",
        "[core]\n\tname = goes on \\\n\there",
        "[core]\n\t1name = x",
        '[core]\n\tname = "never ends',
        "[core]\n\tname = a\\q",
    ),
)
def test_a_file_it_does_not_understand_is_left_to_git(text):
    assert parsed(text) is None


def test_large_or_missing_files_are_not_read(clone, monkeypatch):
    root, _ = clone
    monkeypatch.setattr(gitfiles, "MAX_CONFIG", 10)
    assert standing(root) is None
    assert gitfiles.settings(root / "nowhere") is None
    monkeypatch.setattr(gitfiles, "MAX_PACKED", 1)
    run(root, "pack-refs", "--all")
    assert gitfiles.head_of(root) == ""


def test_which_name_a_branch_gets_here():
    tracked = gitfiles._tracked
    assert tracked(("+refs/heads/*:refs/remotes/o/*",), "refs/heads/a/b") == "refs/remotes/o/a/b"
    assert tracked(("refs/heads/main:refs/remotes/o/m",), "refs/heads/main") == "refs/remotes/o/m"
    assert tracked(("^refs/heads/x", "refs/heads/main"), "refs/heads/main") == ""
    assert tracked(("refs/heads/v*:refs/remotes/o/v*",), "refs/heads/main") == ""
