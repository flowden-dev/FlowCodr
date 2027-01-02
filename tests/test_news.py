"""What counts as news, and that nothing is told twice."""

from dataclasses import replace

import pytest

from flowcodr.news import (
    BRANCH,
    COMMITS,
    FAILED,
    HIDE,
    HOLD,
    KINDS,
    MUTE,
    OWN,
    SHOW,
    TAG,
    Ledger,
    News,
    Wishes,
    gathered,
)
from flowcodr.updates import Incoming, UpdateState

ME = "ada@example.invalid"


def commit(number: int, author="Mara", email="mara@example.invalid") -> Incoming:
    return Incoming(f"{number:07}", author, f"Subject {number}", f"{number:040}", email)


def answer(*commits, root="/r/hub", tip="", behind=None, **more) -> UpdateState:
    behind = len(commits) if behind is None else behind
    return UpdateState(
        root,
        "behind" if behind else "current",
        behind=behind,
        commits=commits,
        tip=tip or (commits[0].oid if commits else "f" * 40),
        own=ME,
        **more,
    )


def test_commits_are_told_once():
    ledger = Ledger()
    first = ledger.heard(answer(commit(2), commit(1)))
    assert [(n.kind, n.title, n.text, n.more) for n in first] == [(COMMITS, "Mara", "Subject 2", 1)]
    assert first[0].oid == commit(2).oid and first[0].email == "mara@example.invalid"
    assert ledger.heard(answer(commit(2), commit(1))) == []
    # only what came on top, although all three are still to be pulled
    more = ledger.heard(answer(commit(3, "Jon"), commit(2), commit(1)))
    assert [(n.title, n.text, n.more) for n in more] == [("Jon", "Subject 3", 0)]


def test_a_pull_is_no_news():
    ledger = Ledger()
    assert ledger.heard(answer(tip="a" * 40)) == []
    assert ledger.heard(answer(tip="b" * 40)) == []


def test_it_lasts_over_a_restart():
    ledger = Ledger()
    ledger.heard(answer(commit(1)))
    again = Ledger(ledger.dump())
    assert again.heard(answer(commit(1))) == []
    assert len(again.heard(answer(commit(2), commit(1)))) == 1
    again.forget(["/r/hub"])
    assert again.dump() == {}
    # a broken file is no reason to fail
    assert Ledger({"a": 3, "b": "../x"}).dump() == {} and Ledger(["x"]).dump() == {}


def test_own_commits_are_their_own_kind():
    news = Ledger().heard(answer(commit(3, "Ada", ME.upper()), commit(2), commit(1, "Jon")))
    assert [(n.kind, n.title, n.more) for n in news] == [(COMMITS, "Mara +1", 1), (OWN, "Ada", 0)]
    nobody = replace(answer(commit(1, "Ada", ME)), own="")
    assert [n.kind for n in Ledger().heard(nobody)] == [COMMITS]


def test_a_branch_far_behind_counts_all():
    """The list of commits is cut, the number is not."""
    news = Ledger().heard(answer(commit(2), commit(1), behind=300))
    assert news[0].more == 299


def test_an_error_changes_nothing():
    ledger = Ledger()
    ledger.heard(answer(commit(1)))
    before = ledger.dump()
    assert ledger.heard(UpdateState("/r/hub", "offline")) == [] and ledger.dump() == before


def test_new_branches_and_tags():
    ledger, old = Ledger(), {"refs/heads/main": "a" * 40, "refs/tags/v1": "a" * 40}
    assert ledger.heard(answer(refs=old)) == [], "the first answer only tells what there is"
    assert ledger.heard(answer()) == [], "an answer without branches says nothing about them"
    now = old | {
        "refs/heads/fix/limit": "b" * 40,
        "refs/tags/v2": "c" * 40,
        "refs/pull/1": "d" * 40,
    }
    found = [(n.kind, n.title, n.oid) for n in ledger.heard(answer(refs=now))]
    assert found == [(BRANCH, "fix/limit", "b" * 40), (TAG, "v2", "c" * 40)]
    assert ledger.heard(answer(refs=old)) == []


def test_many_repositories_become_one_message():
    news = [News(COMMITS, f"/r/{i}", "Mara", "x", more=1) for i in range(5)]
    broken = News(FAILED, "/r/0", "Build failed", "x")
    together, kept = gathered([*news, broken], lambda root: root[-1])
    assert (together.title, together.text) == ("10 new commits", "0, 1, 2 and 2 more")
    assert together.roots == tuple(f"/r/{i}" for i in range(5)) and kept is broken
    assert gathered(news[:3]) == news[:3]
    tags = [News(TAG, f"/r/{i}", "v1", "New tag") for i in range(4)]
    assert gathered(tags)[0].title == "News in 4 repositories"


def test_settings_come_back_as_they_were():
    wishes = Wishes(
        on=False,
        shown=frozenset({TAG}),
        sounds=tuple((kind.name, "bell") for kind in KINDS),
        volume=10,
        file="C:\\x.wav",
        seconds=60,
        stays=True,
        side="left",
        scope="project:3",
        minutes=30,
        sound=False,
        in_front=HIDE,
        gaming=MUTE,
        watching=HOLD,
        programs=("game.exe",),
        tray=True,
    )
    assert Wishes.load(wishes.dump()) == wishes
    assert Wishes.load(Wishes().dump()) == Wishes()


@pytest.mark.parametrize(
    "data",
    (
        None,
        [],
        {"on": "yes", "volume": "loud", "seconds": True, "minutes": 7, "side": "top"},
        {"sounds": {"commits": "horn"}, "scope": 4, "file": None, "shown": "all"},
        {"in_front": "hold", "gaming": "hide", "watching": [], "programs": "a", "sound": 1},
    ),
)
def test_wrong_settings_fall_back(data):
    assert Wishes.load(data) == Wishes()


def test_the_switches_of_earlier_versions_still_count():
    assert Wishes.load({"front": False, "quiet": False}) == Wishes(in_front=HIDE, gaming=SHOW)
    assert Wishes.load({"front": True, "quiet": True}) == Wishes()
    # what was chosen since then is newer
    assert Wishes.load({"front": False, "in_front": MUTE}).in_front == MUTE


@pytest.mark.parametrize(
    ("now", "wanted"),
    (
        ((False, False, False), SHOW),
        ((True, False, False), SHOW),
        ((False, True, False), HOLD),
        ((False, False, True), MUTE),
        # a film that fills the screen is both, and the quieter one counts
        ((False, True, True), HOLD),
        ((True, False, True), MUTE),
    ),
)
def test_the_quietest_situation_counts(now, wanted):
    assert Wishes().quietness(*now) == wanted


def test_a_window_in_front_can_hide_everything():
    wishes = Wishes(in_front=HIDE, gaming=SHOW, watching=SHOW)
    assert wishes.quietness(True, True, True) == HIDE
    assert wishes.quietness(False, True, True) == SHOW


def test_what_was_held_for_hours_is_one_message_for_each_repository():
    held = [
        News(COMMITS, "/r/hub", "Mara", "First", more=1),
        News(FAILED, "/r/hub", "Build failed", "x"),
        News(COMMITS, "/r/tide", "Jonas", "Other"),
        News(FAILED, "/r/hub", "Build failed", "y"),
        News(COMMITS, "/r/hub", "Ada", "Last", oid="9"),
    ]
    told = gathered(held)
    assert [item.text for item in told] == ["x", "Other", "y", "Last"]
    assert told[-1] == News(COMMITS, "/r/hub", "Ada", "Last", more=2, oid="9")


def test_numbers_stay_in_their_range():
    wishes = Wishes.load({"volume": 900, "seconds": -4, "shown": ["tag", "nonsense"]})
    assert (wishes.volume, wishes.seconds, wishes.shown) == (100, 2, frozenset({"tag"}))


def test_what_is_wanted():
    wishes = Wishes()
    assert wishes.wants(COMMITS) and not wishes.wants(OWN)
    assert not replace(wishes, on=False).wants(COMMITS)
    assert wishes.sound_of(FAILED) == "low" and wishes.sound_of("nothing") == "none"
