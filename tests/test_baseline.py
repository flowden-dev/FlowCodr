"""Which warnings are new, and which ones only came back because a file was compiled again."""

import json
from pathlib import Path

import pytest

from flowcodr import baseline
from flowcodr.baseline import NAME, Baseline, Cause, Seen, place_of
from flowcodr.buildlog import Problem
from flowcodr.patch import Patch

ROOT = Path("C:/code/hub")
MODE = ["Release|x64"]


def warning(
    path="src/hub.cpp", line=10, text="'old': unreferenced local variable", code="C4101", **more
):
    return Problem("warning", text, code, str(ROOT / path), line, **more)


def patch(path="src/hub.cpp", at=40, removed="", added="int fresh;"):
    rows = [f"-{removed}"] if removed else []
    rows += [f"+{added}"] if added else []
    old, new = (1, 1) if removed and added else (1, 0) if removed else (0, 1)
    text = (
        f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
        f"@@ -{at},{old} +{at},{new} @@\n" + "\n".join(rows) + "\n"
    )
    return Patch.parse(text.encode(), "sample.patch")


def compiled(*names, full=False):
    return Seen(frozenset(name.casefold() for name in names), full)


def new_ones(problems):
    return [(Path(p.path).name, p.line) for p in problems if p.fresh]


def test_old_warnings_come_back_as_old_ones():
    known = Baseline()
    old = [warning(line=line, text=f"'v{line}': never used") for line in range(5)]
    known.compare(old, ROOT, MODE, compiled("hub.cpp"), head="1")
    again = [warning(line=line + 7, text=f"'v{line}': never used") for line in range(5)]
    found = known.compare(again, ROOT, MODE, compiled("hub.cpp"), Cause.of(patch()), "1", True)
    assert not new_ones(found), "only their lines moved"
    fresh = warning(line=99, text="'other': never used")
    found = known.compare([*again, fresh], ROOT, MODE, compiled("hub.cpp"), Cause.of(patch()), "1")
    assert new_ones(found) == [("hub.cpp", 99)]


def test_without_an_earlier_build_the_changed_lines_decide():
    cause = Cause.of(patch(at=40))
    found = Baseline().compare(
        [warning(line=12), warning(line=41, text="'x': never used")],
        ROOT,
        MODE,
        compiled("hub.cpp"),
        cause,
        test=True,
    )
    assert new_ones(found) == [("hub.cpp", 41)]


def test_a_call_in_another_file_that_no_longer_fits_is_new():
    """The change is in a header, the warning where the function is used."""
    cause = Cause.of(
        patch("src/hub.h", 5, "void SendAll(int count);", "void SendAll(short count);")
    )
    found = Baseline().compare(
        [
            warning("src/app.cpp", 7, "'SendAll': conversion from 'int' to 'short'", "C4244"),
            warning("src/app.cpp", 9, "conversion from 'int' to 'short'", "C4244"),
        ],
        ROOT,
        MODE,
        compiled("app.cpp"),
        cause,
        test=True,
    )
    assert new_ones(found) == [("app.cpp", 7)], "types alone say nothing"


def test_one_more_of_the_same_kind_is_new():
    known = Baseline()
    same = "conversion from 'int' to 'short'"
    known.compare([warning(line=3, text=same)], ROOT, MODE, compiled("hub.cpp"), head="1")
    found = known.compare(
        [warning(line=3, text=same), warning(line=40, text=same), warning(line=80, text=same)],
        ROOT,
        MODE,
        compiled("hub.cpp"),
        Cause.of(patch(at=40)),
        "1",
    )
    assert new_ones(found) == [("hub.cpp", 40), ("hub.cpp", 80)], "the changed line goes first"


def test_new_ones_stay_new_until_the_next_patch():
    known, first, second = Baseline(), Cause.of(patch(at=40)), Cause.of(patch(at=70))
    known.compare([], ROOT, MODE, compiled("hub.cpp"), head="1")
    fresh = warning(line=40, text="'fresh': never used")
    assert new_ones(known.compare([fresh], ROOT, MODE, compiled("hub.cpp"), first, "1"))
    # built once more by hand, and after the commit of the patch
    assert new_ones(known.compare([fresh], ROOT, MODE, compiled("hub.cpp"), None, "1"))
    assert new_ones(known.compare([fresh], ROOT, MODE, compiled("hub.cpp"), None, "2"))
    # the next patch is only tested, so the first one still is the last
    assert not new_ones(known.compare([fresh], ROOT, MODE, compiled(), second, "", True))
    assert new_ones(known.compare([fresh], ROOT, MODE, compiled(), None, "2"))
    assert not new_ones(known.compare([fresh], ROOT, MODE, compiled(), second, "2"))


def test_commits_without_a_patch_begin_again():
    known = Baseline()
    known.compare([], ROOT, MODE, compiled("hub.cpp"), Cause.of(patch()), "1")
    fresh = warning(line=40, text="'fresh': never used")
    assert new_ones(known.compare([fresh], ROOT, MODE, compiled("hub.cpp"), None, "2"))
    later = warning(line=8, text="'pulled': never used")
    found = known.compare([fresh, later], ROOT, MODE, compiled("hub.cpp"), None, "3")
    assert new_ones(found) == [("hub.cpp", 8)], "what the pull brought"


def test_a_patch_that_was_only_tested_teaches_nothing_about_itself():
    known = Baseline()
    known.compare([], ROOT, MODE, compiled("hub.cpp"), head="1")
    fresh, cause = warning(line=40, text="'fresh': never used"), Cause.of(patch())
    for _ in range(2):
        found = known.compare([fresh], ROOT, MODE, compiled("hub.cpp"), cause, test=True)
        assert new_ones(found), "every test of the same patch says the same"
    other = Cause.of(patch(at=70))
    assert new_ones(known.compare([fresh], ROOT, MODE, compiled("hub.cpp"), other, test=True))


def test_what_was_fixed_is_new_when_it_comes_back():
    known = Baseline()
    known.compare([warning()], ROOT, MODE, compiled("hub.cpp"), head="1")
    # another file was compiled, so nothing is known about this one
    known.compare([], ROOT, MODE, compiled("app.cpp"), head="1")
    assert known.known
    known.compare([], ROOT, MODE, compiled("hub.cpp", "app.cpp"), head="1")
    assert not known.known
    assert new_ones(known.compare([warning()], ROOT, MODE, compiled("hub.cpp"), head="1"))


def test_a_header_is_only_judged_after_a_complete_build():
    old = warning("src/wide.h", 3)
    known, cause = Baseline(), Cause.of(patch())
    known.compare([], ROOT, MODE, compiled("hub.cpp"), head="1")
    assert not new_ones(known.compare([old], ROOT, MODE, compiled("app.cpp"), cause, test=True))
    known = Baseline()
    known.compare([], ROOT, MODE, compiled("hub.cpp", full=True), head="1")
    assert new_ones(known.compare([old], ROOT, MODE, compiled("app.cpp"), cause, test=True))


def test_another_configuration_is_no_measure():
    known = Baseline()
    known.compare([], ROOT, ["Debug|x64"], compiled("hub.cpp", full=True), head="1")
    found = known.compare([warning()], ROOT, MODE, compiled("hub.cpp"), Cause.of(patch()), "1")
    assert not new_ones(found), "only the optimizer says some of them"


def test_projects_for_dotnet_are_compiled_as_a_whole():
    known, cause = Baseline(), Cause.of(patch("Lib/Limits.cs"))
    project = str(ROOT / "Lib/Lib.csproj")
    old = warning("Lib/Other.cs", 4, "Possible null reference", "CS8603", project=project)
    known.compare([], ROOT, MODE, compiled("project:lib"), head="1")
    assert new_ones(known.compare([old], ROOT, MODE, compiled("project:lib"), cause, test=True))
    other = warning(
        "App/Other.cs", 4, "Possible null", "CS8603", project=str(ROOT / "App/App.csproj")
    )
    assert not new_ones(
        known.compare([other], ROOT, MODE, compiled("project:app"), cause, test=True)
    )


def test_errors_are_never_marked():
    error = Problem("error", "syntax error", "C2059", str(ROOT / "src/hub.cpp"), 40)
    assert Baseline().compare([error], ROOT, MODE, Seen(), Cause.of(patch())) == [error]


def test_it_is_kept_and_survives_a_broken_file(tmp_path, caplog):
    known = Baseline()
    known.compare([warning()], ROOT, MODE, compiled("hub.cpp"), head="1")
    cause = Cause.of(patch())
    known.compare([warning(line=40, text="'fresh': x")], ROOT, MODE, compiled(), cause, "1")
    known.save(tmp_path)
    again = Baseline.load(tmp_path)
    assert again == known and again.cause.is_about("src/hub.cpp", warning(line=41))
    for text in ("{", "[]", '{"known": 3}', json.dumps({"known": [["a"]]})):
        (tmp_path / NAME).write_text(text)
        assert Baseline.load(tmp_path) == Baseline()
    assert "Known warnings" in caplog.text
    assert Baseline.load(tmp_path / "nothing") == Baseline()


@pytest.mark.parametrize("path", ["C:\\Code\\hub\\src\\Hub.cpp", "c:/code/HUB/src/hub.cpp"])
def test_the_compiler_writes_paths_in_its_own_way(path):
    assert place_of(path, ROOT) == "src/hub.cpp"
    assert place_of("D:\\sdk\\wide.h", ROOT) == "d:/sdk/wide.h"


def test_the_words_of_a_huge_patch_are_left_out(monkeypatch):
    monkeypatch.setattr(baseline, "MAX_WORDS", 3)
    cause = Cause.of(patch(added="alpha beta gamma delta epsilon"))
    assert not cause.words and cause.lines["src/hub.cpp"] == (40,)
