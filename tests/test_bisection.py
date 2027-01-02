"""The search itself, tried on every place where something can have broken."""

from math import ceil, log2

import pytest

from flowcodr.bisection import BROKEN, SKIPPED, WORKS, Search


def run(search: Search, judge) -> int:
    """Answer until it is over. Returns how many looks it took."""
    looks = 0
    while (commit := search.next()) is not None:
        assert commit not in search.verdicts, "nothing is looked at twice"
        search.answer(commit, judge(commit))
        looks += 1
        assert looks <= len(search.commits)
    return looks


def commits(count: int) -> list[str]:
    """The newest first, each with its age as a name."""
    return [str(age) for age in range(count)]


@pytest.mark.parametrize("count", [1, 2, 3, 7, 40])
def test_every_place_is_found(count):
    for guilty in range(count):
        for good in ("", *commits(count)[guilty + 1 :: 3]):
            search = Search(commits(count), good)
            run(search, lambda commit, guilty=guilty: BROKEN if int(commit) <= guilty else WORKS)
            if guilty == count - 1:
                assert search.never_worked and not search.suspects
            else:
                assert search.suspects == (str(guilty),), (count, guilty, good)
                assert not search.never_worked and not search.newest_works


def test_it_takes_few_looks():
    """Young mistakes are found at once, and old ones with a few steps more."""
    for guilty, most in ((0, 2), (1, 4), (30, 2 * ceil(log2(31)) + 3), (900, 2 * 10 + 3)):
        search = Search(commits(2000))
        looks = run(search, lambda c, guilty=guilty: BROKEN if int(c) <= guilty else WORKS)
        assert search.suspects == (str(guilty),) and looks <= most, (guilty, looks)
    search = Search(commits(2000), good="1024")
    assert run(search, lambda c: BROKEN if int(c) <= 700 else WORKS) <= 12


def test_when_the_newest_works_the_search_is_over():
    search = Search(commits(50))
    assert run(search, lambda _: WORKS) == 1
    assert search.newest_works and search.over and not search.suspects and search.left == 0


def test_nothing_to_look_at():
    search = Search([])
    assert search.next() is None and not search.newest_works and not search.never_worked


def test_commits_that_cannot_tell_are_stepped_over():
    """The result is honest: every commit that could not be judged stays a suspect."""
    for count in (8, 21):
        for guilty in range(count - 1):
            for silent in ({guilty + 1}, {guilty, guilty - 1}, set(range(3, 6)), {0}):
                search = Search(commits(count))

                def judge(commit, guilty=guilty, silent=silent):
                    age = int(commit)
                    return SKIPPED if age in silent else BROKEN if age <= guilty else WORKS

                run(search, judge)
                if 0 in silent:
                    assert search.broken < 0 and not search.suspects, "nobody saw it broken"
                    continue
                if search.never_worked:
                    assert all(i in silent or i <= guilty for i in range(count))
                    continue
                found = [int(age) for age in search.suspects]
                assert guilty in found, (count, guilty, silent)
                assert found == sorted(found, reverse=True), "the oldest first"
                assert set(found) <= silent | {search.broken}


def test_only_silent_commits():
    search = Search(commits(6))
    assert run(search, lambda c: BROKEN if c == "0" else SKIPPED) == 6
    assert search.never_worked


def test_how_much_is_left():
    search = Search(commits(100), good="64")
    assert search.left == 0, "nobody knows yet whether it is broken at all"
    search.answer(search.next(), BROKEN)
    assert search.left == 6 and not search.over
    before = search.left
    while (commit := search.next()) is not None:
        search.answer(commit, WORKS)
        assert search.left <= before
        before = search.left
    assert search.left == 0


def test_a_good_commit_from_elsewhere_is_ignored():
    search = Search(commits(5), good="of another branch")
    run(search, lambda c: BROKEN if int(c) < 2 else WORKS)
    assert search.suspects == ("1",)
