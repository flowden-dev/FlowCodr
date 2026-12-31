"""The changed lines of a whole commit on its page, and the list of the commits of many
repositories."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from test_repository_view import click, settled, start, subjects, teams  # noqa: F401

from flowcodr import excerpt
from flowcodr.commits import WORK, Commit, Look, details, look
from flowcodr.excerpt import built, words_of
from flowcodr.lines import ADDED, EQUAL, REMOVED
from flowcodr.merge import Tallies, newest, people
from flowcodr.repopage import PAGE_CHANGES, PAGE_COMMITS

LEFT = Qt.MouseButton.LeftButton
WAIT = 20000


def committed(repo, message="Change"):
    run(repo, "add", "-A")
    run(repo, "commit", "-qm", message)


def shown(engine, repo, oid=""):
    """The rows of the last commit, or of the changes that have none yet."""
    found = look(engine, str(repo))
    commit = found.work if oid == WORK else found.commits[0]
    files = details(engine, commit).files
    result = built(excerpt.read(engine, commit, files))
    rows = result.lines
    signs = {ADDED: "+", REMOVED: "-", EQUAL: " "}
    names = {row: files[index].path for row, index in result.heads.items()}
    texts = []
    for at, (text, kind) in enumerate(zip(rows.text.split("\n"), rows.kinds, strict=True)):
        if at in names:
            texts.append(f"[{names[at]}]")
        elif at in result.breaks:
            texts.append(f"({result.breaks[at]})")
        else:
            texts.append(signs[kind] + text)
    return texts, result, files


def test_every_kind_of_change(repo, engine):
    (repo / "moved.txt").write_text("".join(f"line {i}\n" for i in range(20)))
    (repo / "gone.txt").write_text("one\ntwo\n")
    (repo / "same.txt").write_text("".join(f"row {i}\n" for i in range(9)))
    (repo / "tool.bin").write_bytes(b"\0\1\2")
    committed(repo)
    (repo / "moved.txt").rename(repo / "new name.txt")
    text = (repo / "new name.txt").read_text()
    (repo / "new name.txt").write_text(text.replace("line 9\n", "line nine\n"))
    (repo / "gone.txt").unlink()
    (repo / "same.txt").rename(repo / "other.txt")
    (repo / "tool.bin").write_bytes(b"\0\1\3")
    (repo / "ünder &.py").write_text("-- a sign\n@@ no place @@\ndiff --git a/x b/x\n")
    (repo / "hello.cpp").write_bytes(b"int main() {\r\n    return 2;\r\n}\r\n")
    committed(repo)
    texts, result, files = shown(engine, repo)
    assert len(result.heads) == len(files) == 6
    whole = "\n".join(texts)
    assert "[new name.txt]\n(line 6)\n line 6" not in whole
    at = texts.index("[new name.txt]")
    assert "-line 9" in texts[at:] and "+line nine" in texts[at:]
    at = texts.index("[gone.txt]")
    assert texts[at + 1 : at + 3] == ["-one", "-two"]
    assert texts[texts.index("[other.txt]") + 1] == "(Moved)"
    assert texts[texts.index("[tool.bin]") + 1] == "(Binary file)"
    at = texts.index("[ünder &.py]")
    assert texts[at + 1 : at + 4] == ["+-- a sign", "+@@ no place @@", "+diff --git a/x b/x"]
    # the end of the line is no part of the text
    assert "+    return 2;" in texts


def test_the_first_commit_and_changes_without_one(repo, engine):
    texts, _, _ = shown(engine, repo)
    assert texts == ["[hello.cpp]", "+int main() {", "+    return 1;", "+}"]
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 7;\n}\n")
    (repo / "fresh.txt").write_bytes(b"a\r\nb")
    texts, _, _ = shown(engine, repo, WORK)
    assert texts[texts.index("[fresh.txt]") + 1 :][:2] == ["+a", "+b"]
    assert "-    return 1;" in texts and "+    return 7;" in texts


def test_large_commits_have_limits(repo, engine, monkeypatch):
    (repo / "large.txt").write_text("x\n" * (excerpt.FILE_LINES + 1))
    (repo / "small.txt").write_text("y\n")
    (repo / "wide.txt").write_text("z" * 5000 + "\n")
    committed(repo)
    texts, _, _ = shown(engine, repo)
    assert texts[texts.index("[large.txt]") + 1] == f"({excerpt.FILE_LINES + 1} changed lines)"
    assert "+y" in texts and max(map(len, texts)) == excerpt.MAX_LINE + 2
    monkeypatch.setattr(excerpt, "ALL_LINES", 1)
    texts, _, _ = shown(engine, repo)
    assert "+y" in texts and "(1 changed lines)" in texts
    monkeypatch.setattr(excerpt, "ALL_LINES", 2000)
    monkeypatch.setattr(excerpt, "MAX_BYTES", 200)
    texts, _, _ = shown(engine, repo)
    assert texts.count("(Too large to show here)") == 3


def test_other_encodings(repo, engine):
    (repo / "old.txt").write_bytes("größe\n".encode("cp1252"))
    committed(repo)
    assert "+größe" in shown(engine, repo)[0]


def test_changed_words():
    before, after = words_of("return 1;", "return 22;")
    assert before == ((7, 1),) and after == ((7, 2),)
    # characters outside the usual range count twice for Qt
    assert words_of("😀 a b", "😀 a c")[0] == ((5, 1),)
    assert words_of("same", "same") == ((), ()) and words_of("abc", "xyz") == ((), ())


# many repositories


def commit(root, at, author="A", **values):
    return Commit(root, f"{root}{at}", author, "", at, at, f"{root} {at}", **values)


def test_the_commits_of_many_repositories():
    looks = [
        Look("a", commits=(commit("a", 5, incoming=True), commit("a", 3), commit("a", 1))),
        Look("b", commits=(commit("b", 4, "B", new=True), commit("b", 2))),
        Look("c"),
    ]
    tallies = Tallies()
    found = tallies.all(looks)
    commits_, number = newest(found, None, 3)
    assert [c.when for c in commits_] == [5, 4, 3] and number == 5
    commits_, number = newest(found, lambda c: c.author == "B", 9)
    assert [c.root for c in commits_] == ["b"] and number == 1
    assert people(found) == {"A": 4, "B": 1} and [len(t.fresh) for t in found] == [0, 1, 0]
    assert found[0].days((2.0, 4.0)) == [1, 1]
    # nothing is worked out twice until a repository is read again
    assert tallies.all(looks)[0] is found[0]
    tallies.keep({"b"})
    assert tallies.all(looks)[0] is not found[0] and tallies.all(looks)[1] is found[1]


def test_the_same_repository_in_two_folders():
    one = Look("a", commits=(commit("a", 3), commit("a", 1)))
    twin = Look("b", commits=(commit("b", 4), *one.commits))
    found = Tallies().all([one, twin])
    commits_, number = newest(found, None, 9)
    assert [c.when for c in commits_] == [4, 3, 1] and number == 3


# the page


def test_one_click_shows_what_changed(qtbot, start, teams):  # noqa: F811
    alpha = teams[0]
    (alpha.mate / "second.py").write_text("def second():\n    return 2\n")
    alpha.team_pushes({30: "by the team"}, message="Two files")
    window = start([alpha])
    view = window.repo_view
    detail, feed = view.detail, view.detail.feed
    qtbot.waitUntil(lambda: "by the team" in feed.toPlainText(), timeout=WAIT)
    assert view.pages.currentIndex() == PAGE_COMMITS and detail.files.isVisible()
    assert len(feed.files) == 2 and "return 2" in feed.toPlainText()
    # the list of the files leads to the place in the text
    feed.setMaximumHeight(120)
    qtbot.wait(20)
    rect = detail.files.visualItemRect(detail.files.item(1))
    qtbot.mouseClick(detail.files.viewport(), LEFT, pos=rect.center())
    assert view.pages.currentIndex() == PAGE_COMMITS
    assert feed.file_of(feed.firstVisibleBlock().blockNumber()) == 1
    # what is copied has the names that are only drawn
    feed.selectAll()
    feed.copy()
    copied = QApplication.clipboard().text()
    assert "second.py" in copied and "other.txt" in copied and "+" not in copied.split("\n")[1][:1]
    # Enter opens both versions
    detail.files.setFocus()
    qtbot.keyClick(detail.files, Qt.Key.Key_Return)
    assert view.pages.currentIndex() == PAGE_CHANGES
    # another commit has its own lines, and the ones of the last are gone at once
    qtbot.keyClick(view.changes, Qt.Key.Key_Escape)
    view.commits.setCurrentIndex(view.commits.model().index(len(view.commits.rows()) - 1))
    qtbot.waitUntil(lambda: detail.details is not None, timeout=WAIT)
    assert subjects(view)[-1] == "Start"
    qtbot.waitUntil(lambda: "by the team" not in feed.toPlainText(), timeout=WAIT)


def test_quick_steps_only_show_the_last_one(qtbot, start, teams):  # noqa: F811
    alpha = teams[0]
    for n in range(6):
        alpha.team_pushes({30: f"change {n}"}, message=f"Change {n}")
    window = start([alpha])
    view = window.repo_view
    view.commits.setFocus()
    for _ in range(5):
        qtbot.keyClick(view.commits, Qt.Key.Key_Down)
    settled(qtbot, window)
    qtbot.waitUntil(lambda: view.detail._reading is None, timeout=WAIT)
    text = view.detail.feed.toPlainText()
    assert view.detail.commit.subject in ("Change 0", "Change 1", "Start")
    if view.detail.commit.subject != "Start":
        assert view.detail.commit.subject.casefold() in text


# pictures


@pytest.mark.skipif(sys.platform != "linux", reason="needs the memory checks of glibc")
def test_an_svg_never_reads_freed_memory():
    """Freed memory is overwritten here, so pixels from there are not those of the picture."""
    code = (
        "import sys; from pathlib import Path\n"
        "from PySide6.QtWidgets import QApplication; app = QApplication([])\n"
        "from flowcodr.pictureview import draw_svg\n"
        "data = sys.stdin.buffer.read()\n"
        "print(all(set(zip(*[iter(draw_svg(data)[4])] * 4)) == {(255, 0, 0, 255)}"
        " for _ in range(5)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        input=b"<svg xmlns='http://www.w3.org/2000/svg' width='24' height='24'>"
        b"<rect width='24' height='24' fill='#ff0000'/></svg>",
        capture_output=True,
        env={
            **os.environ,
            "PYTHONPATH": str(Path(excerpt.__file__).parents[1]),
            "MALLOC_PERTURB_": "85",
            "MALLOC_MMAP_THRESHOLD_": "100000",
            "QT_QPA_PLATFORM": "offscreen",
        },
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == [b"True"]
