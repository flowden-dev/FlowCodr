"""The openings of the messages for an agent, and how code is cut out for them."""

import pytest
from conftest import run

from flowcodr import feedback
from flowcodr.buildmodel import RUN, Problem, Report
from flowcodr.commits import Commit
from flowcodr.feedback import (
    Subject,
    build_message,
    culprit_message,
    excerpt,
    misfit_message,
    places,
    without_folders,
)
from flowcodr.patch import Patch

REVIEW, APPLIED = (
    Subject("a.patch", "hub", stage="review"),
    Subject("a.patch", "hub", stage="applied"),
)
ERROR = Problem("error", "no such name", "C2065", "hello.cpp", 2)


def report(**values) -> Report:
    made = Report("/r", "app.sln", ["Release|x64"], problems=[ERROR])
    for name, value in values.items():
        setattr(made, name, value)
    return made


@pytest.mark.parametrize(
    ("values", "subject", "opening"),
    [
        ({}, None, "The build of my project fails. Find the cause"),
        ({"stopped": "memory"}, None, "The build of my project fills the memory"),
        ({}, REVIEW, "I tested your patch `a.patch` and the result does not compile."),
        ({"stopped": "memory"}, APPLIED, "I applied your patch `a.patch` and now the build fills"),
        (
            {"solution": "pyproject.toml", "failed_mode": "Tests"},
            None,
            "On my computer the step `Tests` fails.",
        ),
        (
            {"solution": "pyproject.toml"},
            REVIEW,
            "I tested your patch `a.patch` and the checks fail.",
        ),
        (
            {"solution": "pyproject.toml", "failed_mode": "Lint", "stopped": "memory"},
            APPLIED,
            "I applied your patch `a.patch` and the step `Lint` needs too much memory.",
        ),
        ({"action": RUN}, None, "`app.exe` crashes. Find the cause"),
        ({"action": RUN}, REVIEW, "I tried your patch `a.patch` and `app.exe` crashes."),
        (
            {"action": RUN, "title": "Python error"},
            APPLIED,
            "I applied your patch `a.patch` and `app.exe` shows",
        ),
    ],
)
def test_every_message_begins_with_what_happened(engine, repo, patch, values, subject, opening):
    made = report(**values)
    if made.action == RUN:
        made.problems = [Problem("error", "Access violation", "0xC0000005", source="app.exe")]
    text, _ = build_message(engine, repo, made, subject, patch if subject is not None else None)
    assert text.startswith(opening) and str(repo) not in text


def test_very_many_errors_are_counted(engine, repo, monkeypatch):
    monkeypatch.setattr(feedback, "MAX_ERROR", 200)
    made = report(
        problems=[Problem("error", f"error {n}", "C1", "hello.cpp", n) for n in range(50)]
    )
    text, _ = build_message(engine, repo, made)
    assert "… and 4" in text and "error 49" not in text


def test_a_message_without_errors_has_the_last_lines(engine, repo):
    text, _ = build_message(engine, repo, report(problems=[], lines=["first", "LINK : odd"]))
    assert "LINK : odd" in text


def test_long_files_are_cut_around_the_places():
    text = "\n".join(f"line {n}" for n in range(1, 1001))
    shown = excerpt(text, [(300, 300), (304, 304), (900, 2000)], {300})
    assert ">  300  line 300" in shown and "line 100\n" not in shown
    assert shown.count("…") == 1, "places that are near share one part"
    assert shown.endswith("line 1000") and "line 1001" not in shown
    short = excerpt("a\nb\n", [(1, 1)])
    assert short.split("\n") == ["  1  a", "  2  b"]


def test_names_in_an_error_are_found_in_the_repository(tmp_path):
    known = ["src/hub.cpp", "tests/hub.cpp", "src/main.cpp"]
    assert places("src/hub.cpp(5): error", known) == [("src/hub.cpp", 5)]
    assert places("hub.cpp(5): error", known) == [], "two files have this name"
    assert places("main.cpp(0): error\nmain.cpp(7): error", known) == [("src/main.cpp", 7)]
    assert places("/(5): error\n.../(3): x", known) == []
    assert without_folders("C:/a", tmp_path) == "C:/a"


def test_why_a_patch_does_not_fit(engine, repo):
    (repo / "b.txt").write_text("other\n")
    (repo / "c.bin").write_bytes(b"\0\1")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "More")
    piece = "diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n@@ -1 +1 @@\n-{1}\n+new\n"
    data = (
        piece.format("hello.cpp", "gone")
        + piece.format("b.txt", "other")
        + piece.format("c.bin", "x")
    )
    wrong = Patch.parse(data.encode(), "a.patch")
    text = misfit_message(engine, repo, wrong, REVIEW)
    assert "does not fit my repository" in text and "## `hello.cpp`" in text
    assert "Git has no complaint about: `b.txt`" in text
    assert "This file is binary or larger than 2 MiB." in text
    # the repository itself cannot be read
    (repo / ".git/MERGE_HEAD").write_text("x")
    assert "Finish the active Git operation" in misfit_message(engine, repo, wrong, REVIEW)


def test_the_commit_that_broke_it(engine, repo, monkeypatch):
    for number in range(3):
        (repo / "hello.cpp").write_text(f"int main() {{ return {number}; }}\n" * 20)
        run(repo, "commit", "-qam", f"Step {number}")
    oids = run(repo, "log", "--format=%H", "-3").decode().split()
    found = [Commit(str(repo), oid, "", "", 0, 0, "", ()) for oid in oids]
    text = culprit_message(engine, repo, found[:1], report(), False)
    assert text.startswith(f"The commit `{oids[0][:10]}` broke my project.")
    assert "no such name" in text and "return 2" in text
    seen = culprit_message(engine, repo, found, None, True)
    assert seen.startswith("One of the commits") and "I saw it in the running program." in seen
    monkeypatch.setattr(feedback, "MAX_CULPRIT", 300)
    cut = culprit_message(engine, repo, found, None, True)
    assert "… and more" in cut and cut.count("## Commit") == 1
