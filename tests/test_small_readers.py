"""Files that other programs wrote, damaged or unusual: Python projects, solutions, comments,
texts that are edited, pictures inside of a patch, and results of tests."""

import base64
import os
import zlib
from dataclasses import replace

import pytest
from conftest import run
from cpp_project import fill, solution_text

from flowcodr import cleanup, pythonproject, solution
from flowcodr.cleanup import cleaned, comment_spans, find, new_comments, without
from flowcodr.comparison import Comparison, compared, outlines
from flowcodr.edits import edit_blocker, editable
from flowcodr.engine import FileState
from flowcodr.patch import Patch, PatchError
from flowcodr.preview import Hunk, _literals, sparse
from flowcodr.pythonproject import LINT, PACKAGE, TESTS, PythonError, command, failures
from flowcodr.solution import Mode

# Python projects


def test_where_tests_are_found(tmp_path):
    found = pythonproject._has_tests
    assert not found(tmp_path) and not found(tmp_path / "gone")
    (tmp_path / "test_a.py").write_text("")
    assert found(tmp_path)
    (tmp_path / "test_a.py").unlink()
    (tmp_path / "pytest.ini").write_text("")
    assert found(tmp_path)
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\nnot toml")
    assert pythonproject.settings(tmp_path) == {}
    with pytest.raises(PythonError, match="does not exist"):
        pythonproject.read(tmp_path / "setup.py")


def environment(folder, *packages):
    python = folder / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    python.parent.mkdir(parents=True)
    python.write_text("")
    (folder / ".venv/pyvenv.cfg").write_text("")
    for name in packages:
        (folder / ".venv/Lib/site-packages" / name).mkdir(parents=True)
    return python


def test_the_programs_of_the_steps(tmp_path):
    python, results = environment(tmp_path, "ruff", "PyInstaller"), tmp_path / "r.xml"
    assert "ruff" in command(LINT, tmp_path, python, results, [])
    with pytest.raises(PythonError, match="pytest is not installed in .venv"):
        command(TESTS, tmp_path, python, results, [])
    with pytest.raises(PythonError, match="build script is gone"):
        command(PACKAGE, tmp_path, python, results, [])
    (tmp_path / "app.spec").write_text("")
    assert command(PACKAGE, tmp_path, python, results, [])[-1].endswith("app.spec")
    with pytest.raises(PythonError, match="no step"):
        command(Mode("Odd", ""), tmp_path, python, results, [])
    # a Python without an environment is not asked about packages
    assert pythonproject.has_module(tmp_path / "python", "ruff") is None
    assert pythonproject.interpreter(tmp_path, str(python)) == python


def test_a_package_has_no_python_to_lend(monkeypatch):
    monkeypatch.setattr(pythonproject.sys, "frozen", True, raising=False)
    with pytest.raises(PythonError, match=r"no \.venv"):
        pythonproject.own_python()


def test_results_that_cannot_be_read(tmp_path, monkeypatch):
    place = tmp_path / "results.xml"
    assert failures(place) == []
    place.write_text("<testsuite><testcase><failure message='no'/><system-out/></testcase>")
    assert failures(place) == []
    place.write_text(
        "<testsuite><testcase name='a'><failure message='no'>a.py:3: E</failure>"
        "<system-out>x</system-out></testcase></testsuite>"
    )
    assert [(p.path, p.line) for p in failures(place)] == [("a.py", 3)]
    monkeypatch.setattr(pythonproject, "MAX_RESULTS", 3)
    assert failures(place) == []


# solutions


def test_solutions_in_other_encodings(tmp_path, monkeypatch):
    path = tmp_path / "a.sln"
    path.write_bytes(solution_text(()).encode("utf-16"))
    assert Mode("Release", "x64") in solution.read(path).modes
    path.write_bytes(solution_text(()).replace("Shipping", "Büro").encode("cp1252"))
    assert Mode("Büro", "x64") in solution.read(path).modes
    path.write_text("Microsoft Visual Studio Solution File\nGlobal\nEndGlobal\n")
    with pytest.raises(PatchError, match="no configurations"):
        solution.read(path)
    monkeypatch.setattr(solution, "MAX_BYTES", 10)
    with pytest.raises(PatchError, match="too large"):
        solution.read(path)


def test_the_platform_that_was_open_last(tmp_path):
    """Visual Studio keeps it in a file of its own."""
    found = solution.read(fill(tmp_path))
    folder = tmp_path / ".vs/app/v17"
    folder.mkdir(parents=True)
    assert solution._last_used(found) is None
    (folder / ".suo").write_bytes(b"nothing")
    assert solution._last_used(found) is None
    text = "\0ActiveCfg = Debug|x86;\0"
    (folder / ".suo").write_bytes(b"\1\2" + text.encode("utf-16-le"))
    assert solution._last_used(found) == Mode("Debug", "x86")
    assert solution.suggested(found) == Mode("Release", "x86")


def test_a_search_passes_folders_it_may_not_read(tmp_path, monkeypatch):
    fill(tmp_path)
    (tmp_path / "locked").mkdir()
    scan = os.scandir

    def scandir(path):
        if str(path).endswith("locked"):
            raise PermissionError
        return scan(path)

    monkeypatch.setattr(solution.os, "scandir", scandir)
    assert [path.name for path in solution.find(tmp_path)] == ["app.sln"]


# comments


def test_comments_in_files_nobody_knows():
    assert comment_spans("a.unknownending", "# x") is None
    assert without("a.cpp", "", "int a;\n", ()) == "int a;\n"
    assert new_comments("a.txt", "", "# not code\n") == ()


def test_only_comments_that_can_go_are_removed(monkeypatch):
    """One comment that holds the code together does not keep the others."""
    text = "int a; // one\nint b; // two\nint c; // three\n"
    comments = new_comments("a.cpp", "int a;\nint b;\nint c;\n", text)
    real = cleanup.without

    def careful(path, before, source, chosen):
        if any("two" in source[c.start : c.end] for c in chosen):
            raise PatchError("no")
        return real(path, before, source, chosen)

    monkeypatch.setattr(cleanup, "without", careful)
    kept = cleanup._removable("a.cpp", "", text, comments)
    assert [text[c.start : c.end] for c in kept] == ["// one", "// three"]


def test_broken_python_keeps_its_code():
    same = cleanup._same_code
    assert same("a.py", "def f(:\n  # x\n", "def f(:\n  \n")
    assert not same("a.py", "a = 1  # x\n", "a = 2\n") and not same("a.odd", "a", "a")


def test_files_that_cannot_be_edited_are_left_out(engine, repo):
    (repo / "mixed.cpp").write_bytes(b"int a;\r\nint b;\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "Mixed")
    (repo / "mixed.cpp").write_bytes(b"int a; // new\r\nint b;\n")
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 2; // new\n}\n")
    data = run(repo, "diff", "--binary")
    run(repo, "checkout", "-q", "--", ".")
    review = engine.review(repo, Patch.parse(data))
    found = find(review)
    assert [item.path for item in found] == ["hello.cpp"]
    assert cleaned(review, {}, found) == ({}, 0)
    result, kept = cleaned(review, {item.index: item.comments for item in found}, found)
    assert list(result.values()) == [b"int main() {\n    return 2;\n}\n"] and kept == 0


# texts that are edited


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (None, "no content"),
        (b"a\0b", "Binary"),
        (b"\x81\x8d\xff", "neither UTF-8 nor"),
        (b"\xef\xbb\xbf\xe4", "UTF-8 marker"),
        (b"a\r\nb\n", "mixes"),
        (b"a\rb", "old Mac"),
        ("a\u2028b".encode(), "line separators"),
        (b"x" * (4 * 1024 * 1024 + 1), "4 MiB"),
    ],
)
def test_why_a_text_cannot_be_edited(content, reason):
    with pytest.raises(PatchError, match=reason):
        editable(content)


def test_texts_keep_their_bytes():
    for content in (b"\xef\xbb\xbfa\r\n", "größe\n".encode("cp1252"), b"", b"no end"):
        text = editable(content)
        assert text.encode(text.text) == content
    with pytest.raises(PatchError, match="cannot be saved as cp1252"):
        editable("ü".encode("cp1252")).encode("\u4e2d")


def test_changes_that_have_no_text_to_edit():
    head = (
        b"diff --git a/a.txt b/b.txt\nsimilarity index 100%\nrename from a.txt\nrename to b.txt\n"
    )
    assert "Renamed" in edit_blocker(Patch.parse(head).files[0])


# what a patch shows without its files


def test_known_lines_stand_at_their_place():
    hunks = (
        Hunk(3, (b"old\n",), 3, (b"new\n",)),
        Hunk(6, (), 6, (b"added\n",)),
    )
    assert sparse(hunks, False) == b"\n\nold\n"
    assert sparse(hunks, True) == b"\n\nnew\n\n\nadded\n"


def test_the_bytes_of_a_picture_in_a_patch():
    content = bytes(range(200))
    packed = zlib.compress(content)
    rows = b""
    for at in range(0, len(packed), 52):
        part = packed[at : at + 52]
        size = len(part)
        rows += bytes([size + 64 if size <= 26 else size + 70]) + base64.b85encode(part, pad=True)
        rows += b"\n"
    change = Patch.parse(
        b"diff --git a/a.bin b/a.bin\nindex 1111111..2222222 100644\nGIT binary patch\nliteral 200\n"
        + rows
        + b"\nliteral 200\n"
        + rows
        + b"\n"
    ).files[0]
    assert _literals(change) == (content, content)
    delta = replace(change, raw=change.raw.replace(b"literal", b"delta"))
    assert _literals(delta) == (None, None)


# a comparison goes on without its extras


def test_a_document_that_cannot_be_formatted_is_still_text(monkeypatch):
    monkeypatch.setattr("flowcodr.comparison.compare", lambda *_: 1 / 0)
    work = Comparison(FileState("a.md", b"# A\n"), FileState("a.md", b"# B\n"), "a.md")
    shown = compared(work)
    assert shown.left and shown.right and shown.formatted is None


def test_the_bar_above_the_code_is_an_extra(monkeypatch):
    work = Comparison(FileState("a.cpp", b"int a;\n"), FileState("a.cpp", b"int b;\n"), "a.cpp")
    shown = compared(work)
    monkeypatch.setattr("flowcodr.comparison._outline", lambda *_: 1 / 0)
    assert outlines(shown, "a.cpp", "a.cpp") == ((), ())
