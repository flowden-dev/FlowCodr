"""Older commits in a copy: the copy itself, the search with real builds, and its page."""

import os
import sys
from pathlib import Path

import pytest
from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from test_build_flow import WAIT, opened, place  # noqa: F401

from flowcodr.bisection import BROKEN, SKIPPED, WORKS
from flowcodr.buildlog import Problem
from flowcodr.buildmodel import Report, Setup
from flowcodr.buildpage import PAGE_INVESTIGATOR, PAGE_PROBLEMS
from flowcodr.components import ROLE_INFO
from flowcodr.git import Git
from flowcodr.investigator import ASKING, BY_HAND, FAILED, OVER, PastCommit, failure_of, read_past
from flowcodr.pastcopy import PastCopy, past_folder
from flowcodr.testcopy import CopyError, folder_for

CHECK = (
    "import pathlib, sys\n"
    "text = pathlib.Path('value.txt').read_text()\n"
    "print('value', text)\n"
    "if 'unknown' in text:\n"
    "    print('value.txt(1): error X2: cannot be read'); sys.exit(2)\n"
    "if 'bad' in text:\n"
    "    print('value.txt(1): error X1: the value is bad'); sys.exit(1)\n"
)
COMMAND = f'Check = "{sys.executable}" check.py'.replace("\\", "/")
SETUP = Setup(".", ("Check|$",), test_modes=("Check|$",), commands=(COMMAND,))


def commit(repo: Path, subject: str, **files) -> str:
    for name, text in files.items():
        path = repo / name.replace("__", ".")
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    run(repo, "add", "-A")
    run(repo, "commit", "-qm", subject, "--allow-empty")
    return run(repo, "rev-parse", "HEAD").decode().strip()


@pytest.fixture
def past(place):  # noqa: F811
    """Values that were good, then bad. Returns the repository and its commits by subject."""
    repo = place.folder / "values"
    repo.mkdir()
    run(repo, "init", "-q", "-b", "main")
    (repo / "check.py").write_text(CHECK)
    made = {}
    for subject, text in (
        ("one", "1"),
        ("two", "2"),
        ("three", "3"),
        ("break it", "bad 4"),
        ("five", "bad 5"),
        ("six", "bad 6"),
    ):
        made[subject] = commit(repo, subject, value__txt=text)
    made["notes"] = commit(repo, "notes", notes__md="only text")
    place.store.remember(repo)
    return repo, made


# the copy


def files(folder: Path) -> dict[str, str]:
    """All of them, also those of Git in a repository."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes().decode("latin-1")
        for path in folder.rglob("*")
        if path.is_file()
    }


def test_a_copy_has_exactly_one_commit(past, tmp_path):
    repo, made = past
    (repo / "value.txt").write_text("not committed")
    (repo / "new.txt").write_text("not known to Git")
    before = files(repo)
    copy = PastCopy(Git(), tmp_path / "copies", repo)
    folder = copy.checkout(made["two"])
    assert files(folder) == {"check.py": CHECK, "value.txt": "2"}
    (folder / "made.obj").write_text("of the last build")
    times = (folder / "check.py").stat().st_mtime_ns
    assert files(copy.checkout(made["notes"]))["notes.md"] == "only text"
    assert (folder / "check.py").stat().st_mtime_ns == times, "only what is different is written"
    copy.checkout(made["one"])
    assert not (folder / "notes.md").exists() and (folder / "made.obj").exists()
    assert files(repo) == before, "the repository is only read, also its index and its branch"


def test_a_copy_that_somebody_changed_is_repaired(past, tmp_path):
    repo, made = past
    copy = PastCopy(Git(), tmp_path / "copies", repo)
    folder = copy.checkout(made["two"])
    (folder / "value.txt").write_text("changed by a build")
    (folder / "check.py").unlink()
    assert files(copy.checkout(made["three"])) == {"check.py": CHECK, "value.txt": "3"}
    # the index is gone, so nobody knows what is in the folder
    (folder.parent / "index").unlink()
    (folder / "left.txt").write_text("x")
    assert files(copy.checkout(made["three"])) == {"check.py": CHECK, "value.txt": "3"}


def test_ignored_files_that_a_build_needs_come_along(past, tmp_path):
    repo, _ = past
    (repo / "licensed").mkdir()
    (repo / "licensed/core.h").write_text("// not for everybody")
    (repo / "licensed/notes.tmp").write_text("x")
    newest = commit(repo, "ignore", __gitignore="licensed/\n", **{})
    folder = PastCopy(Git(), tmp_path / "copies", repo).checkout(newest)
    assert (folder / "licensed/core.h").is_file() and not (folder / "licensed/notes.tmp").exists()


def test_a_commit_that_is_missing(past, tmp_path):
    repo, made = past
    copy = PastCopy(Git(), tmp_path / "copies", repo)
    with pytest.raises(ValueError):
        copy.checkout("0" * 40)
    assert files(copy.checkout(made["one"]))["value.txt"] == "1", "it works again afterwards"


def test_the_folder_lies_beside_the_test_copy(tmp_path):
    usual, past_one = folder_for(tmp_path, Path("/a/hub")), past_folder(tmp_path, Path("/a/hub"))
    assert past_one.name == usual.name == "hub" and past_one != usual
    with pytest.raises(CopyError):
        PastCopy(Git(), tmp_path / "hub/copies", tmp_path / "hub")


def test_submodules_follow(past, tmp_path, monkeypatch):
    repo, _ = past
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    other = tmp_path / "other"
    other.mkdir()
    run(other, "init", "-q", "-b", "main")
    commit(other, "a", lib__txt="old")
    run(
        repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(other), "libs/other"
    )
    first = commit(repo, "with a submodule")
    commit(other, "b", lib__txt="new")
    run(repo / "libs/other", "-c", "protocol.file.allow=always", "pull", "-q", "origin", "main")
    second = commit(repo, "a newer submodule")
    copy = PastCopy(Git(), tmp_path / "copies", repo)
    assert (copy.checkout(first) / "libs/other/lib.txt").read_text() == "old"
    assert (copy.checkout(second) / "libs/other/lib.txt").read_text() == "new"
    os.rename(repo / ".git/modules/libs/other", tmp_path / "away")
    with pytest.raises(CopyError, match="libs/other"):
        copy.checkout(first)


# reading


def test_the_past_says_which_commits_matter(past):
    repo, made = past
    run(repo, "checkout", "-q", "-b", "side", made["two"])
    commit(repo, "aside", aside__cpp="int a;")
    run(repo, "checkout", "-q", "main")
    run(repo, "merge", "-q", "--no-ff", "-m", "Merge side", "side")
    from flowcodr.builds import Builds

    commits = read_past(Git(), repo, Builds.matters)
    assert [c.subject for c in commits][:3] == ["Merge side", "notes", "six"]
    merge, notes, six, *_ = commits
    assert merge.files == ("aside.cpp",) and merge.matters, "a merge counts with what it brought"
    assert not notes.matters and six.matters and six.oid == made["six"]
    assert commits[-1].subject == "one" and commits[-1].matters and commits[-1].when > 0
    assert len(read_past(Git(), repo, Builds.matters, most=2)) == 2


def report(*problems, **more):
    return Report("r", ok=False, problems=list(problems), **more)


def test_when_two_builds_fail_in_the_same_way():
    first = report(Problem("error", "x", "C2065", "C:\\a\\Hub.cpp", 3))
    moved = report(Problem("error", "y", "C2065", "/b/hub.cpp", 90), Problem("warning", "w", "C1"))
    other = report(Problem("error", "x", "C1083", "C:\\a\\Hub.cpp", 3))
    assert failure_of(first) == failure_of(moved) != failure_of(other)
    assert failure_of(report(stopped="memory")) == failure_of(report(stopped="memory"))
    assert failure_of(report(Problem("error", "a: b", source="Hub.Tests.A"))) == {
        ("Hub.Tests.A", "hub.tests.a")
    }


# searching


@pytest.fixture
def page(qtbot, place, past):  # noqa: F811
    repo, made = past
    window = opened(qtbot, place)
    window.builds.save_setup(repo, SETUP)
    window.show_builds(str(repo))
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs and bool(view.root), timeout=WAIT)
    window.show_page(PAGE_INVESTIGATOR)
    page = view.investigator
    qtbot.waitUntil(lambda: listed(page) == len(made), timeout=WAIT)
    return page


def listed(page) -> int:
    """The commits, without the days between them."""
    rows = (page.list.item(row).data(ROLE_INFO) for row in range(page.list.count()))
    return sum(isinstance(row, PastCommit) for row in rows)


def choose(page, number: int):
    """The row of a commit, counted from the newest one."""
    item = page.item_of(page.search.commits[number].oid)
    page.list.setCurrentItem(item)
    return page.list.visualItemRect(item).center()


def finish(qtbot, page):
    qtbot.waitUntil(lambda: page.search.state in (OVER, FAILED), timeout=WAIT)
    return page.search


def test_the_commit_is_found(qtbot, page, past):
    repo, made = past
    before = files(repo)
    assert [page.check.itemText(i) for i in range(page.check.count())] == ["Check"]
    qtbot.mouseClick(page.button, Qt.MouseButton.LeftButton)
    assert page.search.running and page.button.text() == " Stop" and not page.check.isEnabled()
    search = finish(qtbot, page)
    assert [c.subject for c in search.culprits] == ["break it"]
    assert page.answer_text.text() == "break it" and page.commit_button.isVisible()
    assert made["notes"] not in search.reports, "only text, so it cannot be the reason"
    assert search.verdict(made["six"]) == BROKEN and len(search.reports) <= 5
    assert page.button.text() == " Search" and files(repo) == before
    view = page.host.build_view
    assert view.builds.report(str(repo)) is None, "these builds are not those of the user"
    assert not page.list.grab().isNull()


def test_a_commit_that_worked_makes_it_shorter(qtbot, page, past):
    _, made = past
    choose(page, 0)
    assert not page.worked.isEnabled(), "the newest one is the broken one"
    choose(page, 4)
    page.worked.click()
    assert page.good == made["three"] and page.worked.isChecked()
    page.button.click()
    search = finish(qtbot, page)
    assert [c.subject for c in search.culprits] == ["break it"]
    assert set(search.reports) <= {made[s] for s in ("break it", "five", "six")}
    page.worked.click()
    assert page.good == ""


def test_another_failure_is_no_answer(qtbot, page, past):
    """A commit that fails for another reason says nothing about this one."""
    repo, _ = past
    for subject, text in (("seven", "unknown"), ("eight", "bad 8")):
        commit(repo, subject, value__txt=text)
    page.search.read()
    qtbot.waitUntil(lambda: listed(page) == 9, timeout=WAIT)
    page.button.click()
    search = finish(qtbot, page)
    assert [c.subject for c in search.culprits] == ["break it"]
    silent = next(c.oid for c in search.commits if c.subject == "seven")
    assert search.verdict(silent) in (SKIPPED, "")


def test_two_commits_that_cannot_be_told_apart(qtbot, page, past):
    repo, _ = past
    for subject, text in (("good again", "7"), ("odd", "unknown"), ("bad again", "bad 9")):
        commit(repo, subject, value__txt=text)
    page.search.read()
    qtbot.waitUntil(lambda: listed(page) == 10, timeout=WAIT)
    page.button.click()
    search = finish(qtbot, page)
    assert [c.subject for c in search.culprits] == ["odd", "bad again"]
    assert page.answer_text.text() == "One of 2 commits" and page.copy_button.isVisible()


def test_when_everything_works(qtbot, page, past):
    repo, _ = past
    commit(repo, "repaired", value__txt="7")
    page.search.read()
    qtbot.waitUntil(lambda: listed(page) == 8, timeout=WAIT)
    page.button.click()
    finish(qtbot, page)
    assert page.answer_text.text() == "The newest commit works" and not page.copy_button.isVisible()


def test_stop(qtbot, page, past):
    repo, _ = past
    slow = f'Check = "{sys.executable}" -c "import time; time.sleep(60)"'.replace("\\", "/")
    page.host.builds.save_setup(repo, Setup(".", ("Check|$",), commands=(slow,)))
    page.button.click()
    qtbot.waitUntil(lambda: page.host.builds.running is not None, timeout=WAIT)
    page.button.click()
    assert not page.search.running and page.answer_text.text() == "Stopped"
    qtbot.waitUntil(lambda: not page.host.builds.active(), timeout=WAIT)
    assert page.search.state == FAILED and not page.search.reports


def test_a_copy_that_cannot_be_made_ends_the_search(qtbot, page, past, monkeypatch):
    """Otherwise it would go through the whole past with the same problem."""

    def refuse(*_):
        raise CopyError("No space left.")

    monkeypatch.setattr(PastCopy, "checkout", refuse)
    page.button.click()
    search = finish(qtbot, page)
    assert search.state == FAILED and page.answer_text.text() == "No space left."


def test_the_message_for_claude(qtbot, page):
    page.button.click()
    search = finish(qtbot, page)
    QApplication.clipboard().clear()
    page.copy_button.click()
    qtbot.waitUntil(lambda: bool(QApplication.clipboard().text()), timeout=WAIT)
    text = QApplication.clipboard().text()
    oid = search.culprits[0].oid[:10]
    assert text.startswith(f"The commit `{oid}` broke my project.")
    assert "X1: the value is bad" in text and "-3" in text and "+bad 4" in text
    assert "break it" in text and "five" not in text


def test_the_menu_of_a_commit(qtbot, page, past, menus):
    repo, made = past
    page.button.click()
    finish(qtbot, page)
    seen = menus("investigatorpage")
    page._menu(choose(page, 1))
    page._menu(page.list.visualItemRect(page.list.item(0)).center())
    assert len(seen) == 1, "the line of a day has no menu"
    entries = {action.text(): action for action in seen[-1].actions() if action.text()}
    assert list(entries) == ["Show commit", "Show problems", "Worked here", "Copy ID"]
    entries["Show problems"].trigger()
    view = page.host.build_view
    assert view.pages.currentIndex() == PAGE_PROBLEMS
    assert view.problems.current().code == "X1"
    entries["Copy ID"].trigger()
    assert QApplication.clipboard().text() == made["six"]
    entries["Show commit"].trigger()
    assert page.host.shows_repos()
    qtbot.waitUntil(lambda: page.host.repo_view._wished is None, timeout=WAIT)


def test_new_commits_end_an_old_result(qtbot, page, past):
    repo, _ = past
    page.button.click()
    finish(qtbot, page)
    page.search.read()
    qtbot.waitUntil(lambda: page.search._job is None, timeout=WAIT)
    assert page.search.culprits, "nothing is new"
    commit(repo, "newer", value__txt="8")
    page.search.read()
    qtbot.waitUntil(lambda: listed(page) == 8, timeout=WAIT)
    assert not page.search.culprits and not page.answer.isVisible()


def test_a_repository_that_is_forgotten(page, past):
    repo, _ = past
    page.button.click()
    page.forget([str(repo)])
    assert page.search is None and not page.active()


# by hand


@pytest.fixture
def viewer(qtbot, place):  # noqa: F811
    """A program with a window, whose mistake nobody but the user sees."""
    repo = place.folder / "viewer"
    repo.mkdir()
    run(repo, "init", "-q", "-b", "main")
    (repo / "pyproject.toml").write_text('[project]\nname = "viewer"\n')
    made = {}
    for number in range(1, 6):
        text = f"import time\nprint('color {number}', flush=True)\ntime.sleep(60)\n"
        made[number] = commit(repo, f"color {number}", main__pyw=text)
    place.store.remember(repo)
    window = opened(qtbot, place)
    window.show_builds(str(repo))
    view = window.build_view
    qtbot.waitUntil(lambda: window.idle() and not view._jobs and bool(view.root), timeout=WAIT)
    window.show_page(PAGE_INVESTIGATOR)
    qtbot.waitUntil(lambda: listed(view.investigator) == 5, timeout=WAIT)
    return view.investigator, made


def test_the_user_looks_at_the_program(qtbot, viewer):
    page, made = viewer
    page.check.setCurrentIndex(page.check.findData(BY_HAND))
    page.button.click()
    programs, seen = page.host.programs, []
    while True:
        qtbot.waitUntil(lambda: page.search.state in (ASKING, OVER, FAILED), timeout=WAIT)
        if page.search.state != ASKING:
            break
        current = page.search.current
        qtbot.waitUntil(lambda: programs.of(page.root, True) is not None, timeout=WAIT)
        running = programs.of(page.root, True)
        qtbot.waitUntil(lambda running=running: bool(running.lines), timeout=WAIT)
        number = int(running.lines[0].split()[-1])
        assert made[number] == current, "the program of this commit"
        assert page.works_button.isVisible() and "Does it work?" in page.answer_text.text()
        seen.append(number)
        (page.broken_button if number >= 3 else page.works_button).click()
        qtbot.waitUntil(lambda running=running: running.over.is_set(), timeout=WAIT)
    assert seen[0] == 5 and [c.subject for c in page.search.culprits] == ["color 3"]
    qtbot.waitUntil(lambda: programs.of(page.root, True) is None, timeout=WAIT)


def test_skip_and_stop_by_hand(qtbot, viewer):
    page, _ = viewer
    page.check.setCurrentIndex(page.check.findData(BY_HAND))
    page.button.click()
    for button in (page.broken_button, page.skip_button):
        qtbot.waitUntil(lambda: page.search.state == ASKING, timeout=WAIT)
        current = page.search.current
        button.click()
        qtbot.waitUntil(
            lambda current=current: page.search.current != current or not page.search.running,
            timeout=WAIT,
        )
    assert SKIPPED in page.search.search.verdicts.values()
    page.button.click()
    assert not page.search.running and WORKS not in page.search.search.verdicts.values()
