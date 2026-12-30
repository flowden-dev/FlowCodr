"""The compact lines behind a comparison, and what is ruled out without starting Git."""

import pickle

import pytest
from conftest import run

from flowcodr import cleanup, lookup
from flowcodr.diff import colors_of, highlighted, line_changes, render
from flowcodr.engine import Engine, FileState
from flowcodr.git import Git
from flowcodr.lines import ADDED, Line, Lines
from flowcodr.markdown import _only_blank
from flowcodr.patch import Patch

CODE = "// täst 𝔘\nint one(int x)\n{\n\treturn x + 1; // tail\n}\n\n/* two\nlines */ int two;\n"


def sides(old: str, new: str, name="a.cpp"):
    return render(FileState(name, old.encode()), FileState(name, new.encode()), name)


def test_they_read_like_a_tuple_of_lines():
    rows = (
        Line("one", 1, "equal", ((0, 3, "#123456", True, False),)),
        Line("", None, "gap"),
        Line("three", 2, "added", (), ((1, 2),)),
    )
    lines = Lines.of(rows)
    assert lines == rows and tuple(lines) == rows and Lines.of(lines) is lines
    assert lines[0] == rows[0] and lines[-1] == rows[-1] and lines[1:] == rows[1:]
    assert len(lines) == 3 and not Lines.of(())
    assert lines.code() == "one\nthree" and lines.text == "one\n\nthree"
    assert lines.row_of(2) == 2 and lines.row_of(3) is None and lines.row_of(0) is None
    assert lines.runs(ADDED) == [(2, 3)]
    with pytest.raises(IndexError):
        lines[3]
    copy = pickle.loads(pickle.dumps(lines))
    assert copy == lines and copy.spans(0) == rows[0].syntax


def test_every_line_keeps_its_text_number_and_colors():
    new = CODE.replace("x + 1", "x + 2").replace("{\n", "{\n\tint y;\n")
    shown = sides(CODE, new)
    for lines, text in ((shown.left, CODE), (shown.right, new)):
        real = [line for line in lines if line.number]
        assert [line.text for line in real] == text.removesuffix("\n").split("\n")
        assert [line.number for line in real] == list(range(1, len(real) + 1))
        assert [line.syntax for line in real] == highlighted(text, "a.cpp")[: len(real)]
        assert lines.longest == max(
            range(len(lines)), key=lambda i: len(lines[i].text) + 3 * lines[i].text.count("\t")
        )
    assert len(shown.left) == len(shown.right)


def test_a_token_over_several_lines_colors_all_of_them():
    colors = colors_of("/* a\n\nb */ int c;", "a.c")
    rows = colors.rows()
    assert rows[0][0][:2] == (0, 4) and rows[1] == () and rows[2][0][:2] == (0, 4)


def test_changes_are_found_where_git_finds_them():
    """A repeated block counts as added below, and only the changed lines are compared."""
    assert line_changes("a\nb\nc", "a\nb\na\nb\nc") == [(2, 2, 2, 4)]
    assert line_changes("a\nb", "a\nb") == []
    assert line_changes("a\nx\nb", "a\nb") == [(1, 2, 1, 1)]
    assert line_changes("", "a") == [(0, 1, 0, 1)]


def test_only_empty_lines_until_the_next_unchanged_one():
    shown = sides("a\nb\n", "a\n\n\nb\n")
    assert _only_blank(shown, 1) and _only_blank(shown, 3)
    assert not _only_blank(sides("a\nb\n", "a\n\nx\nb\n"), 1)


def counted(monkeypatch) -> list:
    calls = []
    real = Git.run

    def count(self, cwd, *args, **more):
        calls.append(args)
        return real(self, cwd, *args, **more)

    monkeypatch.setattr(Git, "run", count)
    return calls


def test_another_repository_is_ruled_out_without_git(repo, patch, tmp_path, monkeypatch):
    other = tmp_path / "other"
    run(tmp_path, "clone", "-q", str(repo), str(other))
    (other / "hello.cpp").write_bytes(b"int main() {\n    run();\n    stop();\n}\n")
    engine = Engine(Git(), tmp_path / "data")
    calls = counted(monkeypatch)
    found = engine.probe(other, patch)
    assert found.status == "conflict" and found.score == 1 and "hello.cpp" in found.reason
    assert calls == []
    assert engine.probe(repo, patch).status == "ready" and calls


@pytest.mark.parametrize(
    "content, status",
    [
        (b"int main() {\n    return 1;\n}\n", "ready"),
        (b"int main() {\n    return 2;\n}\n", "applied"),
        # Git decides about line endings and other encodings
        ("int main() {\n    return 1;\n}\n".encode("utf-16"), "conflict"),
    ],
)
def test_git_is_asked_whenever_it_could_fit(repo, patch, engine, monkeypatch, content, status):
    (repo / "hello.cpp").write_bytes(content)
    calls = counted(monkeypatch)
    assert engine.probe(repo, patch).status == status
    assert calls


def test_a_patch_is_validated_once_for_all_repositories(repo, patch, engine, monkeypatch):
    calls = counted(monkeypatch)
    for _ in range(3):
        engine.validate_inventory(patch, repo)
    assert len(calls) == 1
    changed = Patch.parse(patch.data.replace(b"return 2", b"return 3"), "other.patch")
    engine.validate_inventory(changed, repo)
    assert len(calls) == 2


def test_files_are_only_colored_when_a_comment_can_be_new(monkeypatch):
    colored = []
    real = cleanup.lex
    monkeypatch.setattr(cleanup, "lex", lambda *args: colored.append(1) or real(*args))
    cleanup.comment_spans.cache_clear()
    old = "int a; // old\nint b;\n"
    assert cleanup.new_comments("a.cpp", old, old.replace("int b", "int c")) == ()
    assert not colored
    (found,) = cleanup.new_comments("a.cpp", old, old + "int d; // new\n")
    assert found.text == "new" and len(colored) == 1


def test_a_second_search_reads_nothing_again(monkeypatch):
    class View:
        root = None

        def sides(self):
            files = {f"f{i}.cpp": b"int shared();\n" for i in range(300)}
            return {}, files

    space = lookup.Workspace(None, View())
    read = []
    real = lookup.CodeFile
    monkeypatch.setattr(lookup, "CodeFile", lambda *args: read.append(args[0]) or real(*args))
    for _ in range(2):
        for i in range(300):
            space.file(f"f{i}.cpp")
    assert len(read) == 300
    monkeypatch.setattr(lookup, "CACHED_CHARACTERS", 100)
    space.file("f1.cpp", True)
    space._cache.clear()
    space._cached = 0
    for i in range(20):
        space.file(f"f{i}.cpp")
    assert space._cached <= 100 and len(space._cache) < 20
