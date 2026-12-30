from pathlib import Path

import pytest
from conftest import run

from flowcodr import feedback
from flowcodr.feedback import (
    Remark,
    Subject,
    dump_remarks,
    load_remarks,
    looks_like_error,
    misfit_message,
    moved,
    places,
    problem_message,
    remarks_message,
    without_folders,
)
from flowcodr.patch import Patch

KNOWN = ["src/hub.cpp", "src/ui/main.cpp", "tools/main.cpp", "app/run.py", "größe/ü x.cpp"]


def test_remarks_become_one_message():
    remarks = [
        Remark("src/hub.cpp", 4, 5, "Why this?", code="    a();\n    b();", scope="Hub::run"),
        Remark("app/run.py", 9, 9, "Rename it.\nTo `load`.", after=False, code="def x():"),
    ]
    assert remarks_message(remarks) == (
        "`src/hub.cpp:4-5`, in `Hub::run`\n"
        "```cpp\n> 4      a();\n> 5      b();\n```\n"
        "Comment: Why this?\n\n"
        "`app/run.py:9`, before the patch\n"
        "```python\n> 9  def x():\n```\n"
        "Comment: Rename it.\nTo `load`.\n"
    )


def test_a_remark_has_the_lines_around_it():
    text = "import io\n\nfrom PIL import Image\n\nfrom .git import Git\n"
    remark = Remark("a.py", 4, 4, "test")
    assert remarks_message([remark], lambda path, after: text) == (
        "`a.py:4`\n```python\n"
        "  2\n  3  from PIL import Image\n> 4\n  5  from .git import Git\n"
        "```\nComment: test\n"
    )
    # without the file there is no code for an empty line
    assert remarks_message([remark]) == "`a.py:4`\nComment: test\n"
    changed = Remark("a.py", 4, 4, "test", code="gone()")
    assert "> 4  gone()\n```" in remarks_message([changed], lambda *_: text)


def test_code_with_fences_stays_intact():
    text = remarks_message([Remark("a.md", 1, 1, "x", code="```\ncode\n```")])
    assert "````markdown" in text or "````" in text


def test_remarks_survive_storage_and_broken_rows():
    remark = Remark("a.cpp", 1, 2, "text", False, "code", "f")
    assert load_remarks(dump_remarks([remark])) == [remark]
    assert load_remarks("nothing") == []
    assert load_remarks([{"path": "a"}, None, 3, *dump_remarks([remark])]) == [remark]


def test_remarks_follow_their_code():
    remark = Remark("a.cpp", 3, 3, "text", code="    call();")
    assert moved(remark, ["a", "    call();", "b", "c", "    call();"]).line == 2
    assert moved(remark, ["gone"]) == remark


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (r"1>C:\dev\hub\src\hub.cpp(14,17): error C2065: 'x'", [("src/hub.cpp", 14)]),
        ("src/hub.cpp:14:17: error: 'x' was not declared", [("src/hub.cpp", 14)]),
        ('  File "/home/me/hub/app/run.py", line 7, in load', [("app/run.py", 7)]),
        ("Error\tC2065\t'x'\thub\tC:\\dev\\hub\\src\\hub.cpp\t14\t", [("src/hub.cpp", 14)]),
        ("größe/ü x.cpp(3): error C1", [("größe/ü x.cpp", 3)]),
        # two files have this name and nothing tells them apart
        ("main.cpp(3): error C1", []),
        ("ui\\main.cpp(3): error C1", [("src/ui/main.cpp", 3)]),
        ("C:\\Program Files\\MSVC\\include\\vector(12): error", []),
        ("nothing to see", []),
    ],
)
def test_places_in_errors(text, expected):
    assert places(text, KNOWN) == expected


def test_error_detection():
    assert looks_like_error("a.cpp(3): error C2065: 'x': undeclared identifier")
    assert looks_like_error("Traceback (most recent call last):\n  ...")
    assert not looks_like_error("a shopping list\nwith milk")
    assert not looks_like_error("")


def test_personal_folders_do_not_reach_the_message():
    home = str(Path.home())
    text = without_folders(f"{home}/dev/hub/src/a.cpp and {home}/other", Path(home, "dev/hub"))
    assert text == "src/a.cpp and ~/other"


def test_misfit_message_has_error_code_and_repository(repo, engine, patch):
    text = "// moved down\n\nint main() {\n    return 7;\n}\n"
    (repo / "hello.cpp").write_text(text, newline="\n")
    message = misfit_message(engine, repo, patch, Subject("hello.patch", repo.name, title="Two"))
    assert "`hello.patch` does not fit my repository" in message
    assert "patch failed: hello.cpp:1" in message
    assert "-    return 1;" in message
    assert "return 7;" in message
    assert "The patch is about: Two" in message
    assert "not committed yet: `hello.cpp`" in message
    assert str(repo.parent) not in message


def test_misfit_message_for_missing_and_existing_files(repo, engine, patch):
    (repo / "hello.cpp").unlink()
    message = misfit_message(engine, repo, patch, Subject("hello.patch", repo.name))
    assert "This file does not exist in my repository." in message
    raw = (
        b"diff --git a/new.cpp b/new.cpp\nnew file mode 100644\n--- /dev/null\n"
        b"+++ b/new.cpp\n@@ -0,0 +1 @@\n+int a;\n"
    )
    (repo / "new.cpp").write_text("int b;\n")
    message = misfit_message(
        engine, repo, Patch.parse(raw, "n.patch"), Subject("n.patch", repo.name)
    )
    assert "int b;" in message


def test_problem_message_shows_the_named_code(repo, engine, patch):
    engine.apply(engine.review(repo, patch))
    message, count = problem_message(
        engine,
        repo,
        patch,
        Subject("hello.patch", repo.name, stage="applied"),
        f"{repo}/hello.cpp(2,5): error C1: bad\n",
    )
    assert count == 1
    assert "I applied your patch `hello.patch` and there is a problem" in message
    assert "## `hello.cpp` (changed by the patch)" in message
    assert "+    return 2;" in message
    assert "applied but not committed" in message
    assert str(repo) not in message


def test_long_messages_are_cut_but_keep_the_request(repo, engine, patch, monkeypatch):
    monkeypatch.setattr(feedback, "MAX_MESSAGE", 700)
    message, _ = problem_message(
        engine, repo, patch, Subject("hello.patch", repo.name), "hello.cpp(1): error\n" * 20
    )
    assert "left out because of their length" in message
    assert "send me a new version" in message


def test_repository_without_commits(tmp_path, engine, patch):
    folder = tmp_path / "empty"
    folder.mkdir()
    run(folder, "init", "-q")
    message = misfit_message(engine, folder, patch, Subject("hello.patch", "empty"))
    assert "does not exist in my repository" in message
