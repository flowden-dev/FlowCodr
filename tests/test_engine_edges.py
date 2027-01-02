"""Repositories that are unusual, and things that change or fail in the middle of the work. Nothing
may be written then, or the way back has to be there."""

import os
import stat
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import run
from test_commit import make_patch

from flowcodr import commits, testcopy
from flowcodr import engine as module
from flowcodr.commits import Changed, Commit, comparison, page_of, repositories_in
from flowcodr.engine import (
    ApplyError,
    CommitError,
    FileState,
    Outdated,
    UndoError,
    _chunks,
    _line_endings,
    repository_image,
    snapshot,
)
from flowcodr.git import Git, GitError, find_git, git_candidates
from flowcodr.patch import Patch, PatchError
from flowcodr.testcopy import CopyError, Mirror

HELLO = "hello.cpp"
needs_links = pytest.mark.skipif(os.name == "nt", reason="links need extra rights on Windows")


def state(repo) -> bytes:
    return run(repo, "status", "--porcelain")


# repositories that are refused


@needs_links
def test_links_never_lead_somewhere_else(engine, repo, patch, tmp_path):
    outside = tmp_path / "outside.cpp"
    outside.write_bytes((repo / HELLO).read_bytes())
    (repo / HELLO).unlink()
    (repo / HELLO).symlink_to(outside)
    with pytest.raises(PatchError, match="Symlink"):
        engine.review(repo, patch)
    (repo / HELLO).unlink()
    os.link(outside, repo / HELLO)
    with pytest.raises(PatchError, match="Hard-linked"):
        engine.review(repo, patch)


def test_folders_in_the_way(engine, repo):
    def added(path):
        return Patch.parse(
            f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            "@@ -0,0 +1 @@\n+x\n".encode()
        )

    with pytest.raises(PatchError, match="not a directory"):
        engine.review(repo, added("hello.cpp/a.txt"))
    nested = repo / "nested"
    nested.mkdir()
    run(nested, "init", "-q")
    with pytest.raises(PatchError, match="nested repository"):
        engine.review(repo, added("nested/a.txt"))
    (repo / "b.txt").mkdir()
    with pytest.raises(PatchError, match="not a regular file"):
        engine.review(repo, added("b.txt"))


def test_a_sparse_checkout_is_refused(engine, repo, patch):
    run(repo, "config", "core.sparseCheckout", "true")
    with pytest.raises(PatchError, match="Sparse"):
        engine.review(repo, patch)
    run(repo, "config", "core.sparseCheckout", "false")
    assert engine.review(repo, patch)


def test_files_that_are_too_large(repo, monkeypatch):
    monkeypatch.setattr(module, "MAX_FILE_BYTES", 10)
    with pytest.raises(PatchError, match="exceeds 32 MiB"):
        snapshot(repo, (HELLO,))
    monkeypatch.undo()
    monkeypatch.setattr(module, "MAX_TOTAL_BYTES", 10)
    with pytest.raises(PatchError, match="256 MiB"):
        snapshot(repo, (HELLO,))


def test_pictures_of_a_document_stay_inside_of_the_repository(repo, monkeypatch):
    (repo / "a.png").write_bytes(b"picture")
    assert repository_image(repo, "a.png") == b"picture"
    assert repository_image(repo, "../outside.png") is None
    assert repository_image(repo, "gone.png") is None
    monkeypatch.setattr(module, "MAX_PREVIEW_IMAGE", 3)
    assert repository_image(repo, "a.png") is None


def test_line_endings_in_words():
    assert _line_endings([b"a\r", b"b\r"]) == "CRLF" and _line_endings([b"a"]) == "LF"
    assert _line_endings([b"a\r", b"b"]) == "mixed" and _line_endings([]) == ""


def test_long_lists_of_files_are_split():
    """Windows has a limit for the length of a command."""
    parts = list(_chunks([f"{n:>100}" for n in range(200)], 6000))
    assert len(parts) > 2 and sum(map(len, parts)) == 200 and list(_chunks([])) == []


# changes in the middle


def test_the_repository_changes_while_it_is_checked(engine, repo, patch, monkeypatch):
    real, count = engine.repo_state, []

    def moving(folder):
        found = real(folder)
        count.append(1)
        return replace(found, head=b"other") if len(count) == 2 else found

    monkeypatch.setattr(engine, "repo_state", moving)
    with pytest.raises(PatchError, match="changed during preview"):
        engine.review(repo, patch)


def test_a_last_look_before_writing(engine, repo, patch, monkeypatch):
    """Saving the recovery copy takes a moment, and somebody can save a file in it."""
    review = engine.review(repo, patch)
    before, real = (repo / HELLO).read_bytes(), engine._backup

    def slow(fresh):
        (repo / HELLO).write_bytes(before + b"// edit\n")
        return real(fresh)

    monkeypatch.setattr(engine, "_backup", slow)
    with pytest.raises(Outdated, match="nothing applied") as caught:
        engine.apply(review)
    assert caught.value.backup and b"return 1" in (repo / HELLO).read_bytes()
    (repo / HELLO).write_bytes(before)

    def unreadable(fresh):
        monkeypatch.setattr(engine, "attributes", lambda *_, **__: 1 / 0)
        raise OSError("disk full")

    monkeypatch.setattr(engine, "_backup", unreadable)
    with pytest.raises(ApplyError, match="Recovery files not saved"):
        engine.apply(review)
    assert (repo / HELLO).read_bytes() == before


def test_a_check_that_fails_after_the_recovery_copy(engine, repo, patch, monkeypatch):
    review, real = engine.review(repo, patch), engine._backup

    def then_fails(fresh):
        backup = real(fresh)

        def broken(*_, **__):
            raise PatchError("no answer")

        monkeypatch.setattr(engine, "repo_state", broken)
        return backup

    monkeypatch.setattr(engine, "_backup", then_fails)
    with pytest.raises(ApplyError, match="Final check failed") as caught:
        engine.apply(review)
    assert caught.value.backup.is_file() and state(repo) == b""


def test_the_result_cannot_be_checked(engine, repo, patch, monkeypatch):
    """Git wrote the files, and then the drive went away. The recovery copy is named."""
    review, real = engine.review(repo, patch), engine.git.apply

    def applied(*args, **options):
        result = real(*args, **options)
        if "--verbose" in args:

            def broken(*_):
                raise OSError("drive gone")

            monkeypatch.setattr(module, "snapshot", broken)
        return result

    monkeypatch.setattr(engine.git, "apply", applied)
    with pytest.raises(ApplyError, match="needs inspection") as caught:
        engine.apply(review)
    monkeypatch.undo()
    assert engine.undo(caught.value.backup) and state(repo) == b""


def test_a_patch_that_changes_nothing(engine, repo, monkeypatch):
    """The mode of a file is nothing that Windows keeps."""
    patch = Patch.parse(b"diff --git a/hello.cpp b/hello.cpp\nold mode 100644\nnew mode 100755\n")
    run(repo, "config", "core.fileMode", "false")
    with pytest.raises(PatchError):
        monkeypatch.setattr(module, "snapshot", lambda *_: ())
        engine.review(repo, patch)


# undo, commit and push


def test_an_undo_that_cannot_write_puts_everything_back(engine, repo, monkeypatch):
    def change():
        (repo / HELLO).write_text("int main() {}\n")
        (repo / "new.txt").write_text("x\n")

    patch = Patch.parse(make_patch(repo, change))
    applied = engine.apply(engine.review(repo, patch))
    after = (repo / HELLO).read_bytes()
    real, count = os.replace, []

    def refuse(source, target):
        count.append(target)
        raise PermissionError("in use")

    monkeypatch.setattr(module.os, "replace", refuse)
    with pytest.raises(UndoError, match="nothing changed"):
        engine.undo(applied.backup)
    assert (repo / HELLO).read_bytes() == after and (repo / "new.txt").is_file()
    assert not list(repo.glob(".flowcodr-*"))
    monkeypatch.setattr(module.os, "replace", real)
    engine.undo(applied.backup)
    assert state(repo) == b"" and count


def test_an_undo_after_a_commit_says_so(engine, repo, patch):
    applied = engine.apply(engine.review(repo, patch))
    run(repo, "commit", "-qam", "Kept")
    with pytest.raises(UndoError, match="already committed"):
        engine.undo(applied.backup)


def test_a_push_needs_a_branch(engine, repo):
    run(repo, "checkout", "-q", "--detach")
    with pytest.raises(CommitError, match="HEAD is detached"):
        engine.push(repo)


def test_a_patch_from_other_contents(engine, repo):
    with pytest.raises(PatchError, match="Nothing to change"):
        engine.patch_for(repo, {HELLO: (repo / HELLO).read_bytes()}, "a.patch")
    made = engine.patch_for(repo, {HELLO: b"int main() {}\n"}, "a.patch")
    assert made.paths == (HELLO,)


# the commits of a repository


def test_reasons_in_words():
    reason = commits._reason
    assert "belongs to another user" in reason("fatal: detected dubious ownership in repository")
    assert "no Git repository" in reason("fatal: not a git repository (or any)")
    assert reason("fatal: bad object HEAD.\nmore") == "Bad object HEAD." and reason("")


def test_files_that_are_not_committed(engine, repo, monkeypatch):
    commit = Commit(str(repo), commits.WORK, "", "", 0, 0, "1 changed file", ())
    (repo / "big.txt").write_text("x" * 100)
    change = Changed("big.txt", "big.txt", "Added", "", "", (0, 1), work=True)
    assert comparison(engine, commit, change).after.content == b"x" * 100
    (repo / "big.txt").unlink()
    assert comparison(engine, commit, change).after.content is None, "deleted in the meantime"
    monkeypatch.setattr(commits, "MAX_FILE_BYTES", 10)
    (repo / "big.txt").write_text("x" * 100)
    with pytest.raises(PatchError, match="larger than 32 MiB"):
        comparison(engine, commit, change)
    oid = run(repo, "rev-parse", f"HEAD:{HELLO}").decode().strip()
    old = Changed(HELLO, HELLO, "Modified", oid, oid, (1, 1))
    with pytest.raises(PatchError, match="larger than 32 MiB"):
        comparison(engine, replace(commit, oid="a" * 40), old)


@needs_links
def test_a_link_is_shown_as_its_target(repo):
    (repo / "link").symlink_to("somewhere/else")
    assert commits._file_now(repo, "link").content == b"somewhere/else"
    with pytest.raises(PatchError, match="could not be read"):
        (repo / "folder").mkdir()
        commits._file_now(repo, "folder")


def test_line_endings_of_windows_are_no_change():
    before = FileState("a.txt", b"one\ntwo\nthree\n")
    now = FileState("a.txt", b"one\r\n2\r\nthree\r\n")
    change = Changed("a.txt", "a.txt", "Modified", "a", "b", (1, 1), work=True)
    assert commits._as_in_git(now, before, change).content == b"one\n2\nthree\n"
    # really another line ending, so every line is a change
    whole = replace(change, counts=(3, 3))
    assert commits._as_in_git(now, before, whole) is now


def test_the_page_of_a_repository(tmp_path, repo):
    assert page_of(tmp_path) == "" == page_of(repo)
    run(repo, "remote", "add", "origin", "https://github.com/example/hub.git")
    assert page_of(repo) == "https://github.com/example/hub"
    (repo / ".git/config").unlink()
    assert page_of(repo) == ""


def test_a_search_in_folders_has_an_end(engine, tmp_path, monkeypatch):
    for name in "abcd":
        (tmp_path / "many" / name).mkdir(parents=True)
        run(tmp_path / "many" / name, "init", "-q")
    monkeypatch.setattr(commits, "SEARCHED_FOLDERS", 2)
    assert len(repositories_in(engine, tmp_path / "many")) == 2


# Git itself


def test_where_git_is_looked_for(tmp_path):
    """Windows has it in many places, and not always on the path."""
    env = {"ProgramFiles": str(tmp_path / "pf"), "LOCALAPPDATA": str(tmp_path / "local")}
    bundled = (
        tmp_path / "pf/Microsoft Visual Studio/2022/Community/Common7/IDE/CommonExtensions/"
        "Microsoft/TeamFoundation/Team Explorer/Git/cmd/git.exe"
    )
    desktop = tmp_path / "local/GitHubDesktop/app-3.4.0/resources/app/git/cmd/git.exe"
    for place in (bundled, desktop):
        place.parent.mkdir(parents=True)
        place.write_bytes(b"")
    found = git_candidates("C:/own/git.exe", env)
    assert found[0] == "C:/own/git.exe"
    if os.name == "nt":
        assert str(bundled) in found and str(desktop) in found


def test_without_git(monkeypatch, tmp_path):
    monkeypatch.setattr("flowcodr.git.git_candidates", lambda *_: [str(tmp_path / "git")])
    with pytest.raises(GitError, match="Git not found"):
        find_git()


@pytest.mark.skipif(os.name == "nt", reason="a script stands for the program")
def test_another_program_is_not_git(tmp_path):
    place = tmp_path / "git"
    place.write_text("#!/bin/sh\necho hello\n")
    place.chmod(0o755)
    with pytest.raises(GitError, match="did not identify itself"):
        Git(str(place))


# the copy for a test


def mirror(engine, repo, tmp_path) -> Mirror:
    return Mirror(engine.git, tmp_path / "copies", repo)


def test_files_become_folders_and_back(engine, repo, tmp_path):
    (repo / "part").write_text("x")
    copy = mirror(engine, repo, tmp_path)
    assert (copy.refresh().root / "part").read_text() == "x"
    (repo / "part").unlink()
    (repo / "part").mkdir()
    (repo / "part/inside").write_text("y")
    assert (copy.refresh().root / "part/inside").read_text() == "y"


def test_read_only_files_are_replaced(engine, repo, tmp_path):
    """Git objects and files from a version control of the past are read-only."""
    copy = mirror(engine, repo, tmp_path)
    target = copy.refresh().root / HELLO
    target.chmod(stat.S_IREAD)
    changed = FileState(HELLO, b"int main() {}\n")
    assert copy.refresh((changed,)).copied == 1 and target.read_bytes() == changed.content
    target.chmod(stat.S_IREAD)
    assert copy.refresh((FileState(HELLO, None),)).removed == 1 and not target.exists()
    assert testcopy.used_space(tmp_path / "copies") >= 0
    testcopy.clear(tmp_path / "copies")
    assert not copy.folder.exists()


def test_places_a_copy_cannot_have(engine, repo, tmp_path, monkeypatch):
    with pytest.raises(CopyError, match="inside of the repository"):
        Mirror(engine.git, repo / "build", repo)
    copy = mirror(engine, repo, tmp_path)
    with pytest.raises(CopyError, match="Unsafe path"):
        copy._target("../../outside")
    usage = type("Usage", (), {"free": 1000})
    monkeypatch.setattr(testcopy.shutil, "disk_usage", lambda _: usage)
    with pytest.raises(CopyError, match="Not enough space"):
        copy.refresh()


def test_a_file_that_disappears_while_it_is_copied(engine, repo, tmp_path):
    copy = mirror(engine, repo, tmp_path)
    assert copy._copy(Path(repo / "gone"), tmp_path / "x") == 0
