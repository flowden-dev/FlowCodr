"""Private words: how they are written, where they count, and that they stay private."""

import json
from dataclasses import replace

import pytest
from conftest import run
from test_commit import make_patch

from flowcodr import protection
from flowcodr.leaks import AUTHOR, MESSAGE, Added
from flowcodr.patch import Patch
from flowcodr.protection import Protection, Visibility, remotes
from flowcodr.words import (
    CHOSEN,
    EVERYWHERE,
    EXPRESSION,
    PUBLIC,
    TEXT,
    WHOLE,
    Guard,
    Target,
    WordGroup,
    counts_for,
    guard_for,
    load,
    owner_of,
    web_address,
)

GROUP = WordGroup("Project", ("Blue harbor",), scope=EVERYWHERE)


def found(group: WordGroup, line: str) -> list[str]:
    return [leak.shown for leak in Guard((group,)).in_added([Added("a.md", ((1, line),))])]


@pytest.mark.parametrize(
    "text",
    (
        "Blue harbor",
        "BLUE HARBOR",
        "BlueHarbor",
        "blueharbor.example",
        "blue_harbor",
        "blue-harbor",
        "my.blue.harbor.app",
        "BLUE__HARBOR_KEY",
        "libblueharbor.so",
        "Blüe harbor",
        "https://blue - harbor",
    ),
)
def test_every_way_to_write_a_name(text):
    assert len(found(GROUP, f"see {text} there")) == 1


@pytest.mark.parametrize("text", ("blue", "harbor blue", "blue and harbor", "bluer harbor", ""))
def test_words_that_only_look_alike(text):
    assert found(GROUP, text) == []


@pytest.mark.parametrize(
    ("mode", "word", "line", "count"),
    (
        (WHOLE, "gull", "a gull, gulls and seagull", 1),
        (WHOLE, "gull", "my_gull_key", 1),
        (WHOLE, "C++", "use C++ now", 1),
        (TEXT, "gull", "seagull", 1),
        (TEXT, "a.b", "axb", 0),
        (EXPRESSION, r"gull-\d+", "gull-12 gull-x", 1),
    ),
)
def test_other_ways_to_compare(mode, word, line, count):
    assert len(found(WordGroup("x", (word,), mode), line)) == count


def test_upper_and_lower_case():
    strict = replace(GROUP, mode=TEXT, case=True)
    assert found(strict, "Blue harbor, blue harbor, BLUE HARBOR") == ["Blue harbor"]
    # the same name only counts once per line, however it is written
    assert len(found(GROUP, "Blue harbor, BlueHarbor, BLUE_HARBOR")) == 1


def test_every_line_is_named():
    lines = tuple((n, "blue harbor") for n in range(1, 4))
    leaks = Guard((GROUP,)).in_added([Added("a.md", lines)])
    assert [leak.line for leak in leaks] == [1, 2, 3] and len({leak.mark for leak in leaks}) == 1


def test_what_is_allowed():
    group = replace(GROUP, allowed=("blueharbor.example",))
    assert found(group, "mail to info@blueharbor.example") == []
    assert found(group, "blueharbor.example and Blue harbor") == ["Blue harbor"]


def test_which_parts_of_a_change():
    files = [
        Added("src/blue_harbor.cpp", (), named=True),
        Added("src/blue_harbor_old.cpp", ((3, "int a;"),)),
        Added("notes.lock", ((1, "blue harbor"),)),
        Added(MESSAGE, ((1, "Port it from Blue Harbor"),), commit="abc1234"),
        Added(AUTHOR, ((1, "Blue Harbor <x@example.invalid>"),)),
    ]
    every = Guard((replace(GROUP, skip="*.lock"),)).in_added(files)
    assert [(leak.path, leak.line) for leak in every] == [
        ("src/blue_harbor.cpp", 0),
        (MESSAGE, 1),
        (AUTHOR, 1),
    ]
    assert all(leak.private and leak.kind == "Project" for leak in every)
    less = Guard((replace(GROUP, names=False, messages=False),)).in_added(files)
    assert [leak.path for leak in less] == ["notes.lock"]


def test_an_ignored_word_is_only_ignored_in_its_repository():
    here, there = Guard((GROUP,), "/r/a"), Guard((GROUP,), "/r/b")
    (leak,) = here.in_added([Added("a", ((1, "BlueHarbor"),))])
    assert here.without([leak.mark]).in_added([Added("b", ((1, "blue harbor"),))]) == ()
    assert len(there.without([leak.mark]).in_added([Added("b", ((1, "blue harbor"),))])) == 1
    assert "harbor" not in leak.mark


@pytest.mark.parametrize(
    ("url", "web", "owner"),
    (
        (
            "https://github.com/Harbor-Works/app.git",
            "https://github.com/Harbor-Works/app.git",
            "Harbor-Works",
        ),
        (
            "git@github.com:Harbor-Works/app.git",
            "https://github.com/Harbor-Works/app.git",
            "Harbor-Works",
        ),
        (
            "ssh://git@git.example.invalid:2222/team/app",
            "https://git.example.invalid/team/app",
            "team",
        ),
        ("http://intern/team/app", "", ""),
        ("C:\\repos\\app", "", ""),
        ("/srv/app.git", "", ""),
        ("../app", "", ""),
        ("file:///srv/app", "", ""),
        ("", "", ""),
    ),
)
def test_addresses(url, web, owner):
    assert (web_address(url), owner_of(url)) == (web, owner)


OPEN = "https://github.com/ada/tool"


@pytest.mark.parametrize(
    ("group", "target", "counts"),
    (
        ({"scope": PUBLIC}, Target("/a", OPEN, True), True),
        ({"scope": PUBLIC}, Target("/a", OPEN, False), False),
        # nobody knows, so it is protected
        ({"scope": PUBLIC}, Target("/a", OPEN, None), True),
        ({"scope": PUBLIC}, Target("/a"), True),
        ({"scope": PUBLIC, "owners": ("ADA",)}, Target("/a", OPEN, True), False),
        ({"scope": EVERYWHERE, "owners": ("ada",)}, Target("/a", OPEN, True), False),
        ({"scope": EVERYWHERE}, Target("/a", OPEN, False), True),
        ({"scope": CHOSEN, "projects": (2,)}, Target("/a", projects=frozenset({2})), True),
        ({"scope": CHOSEN, "projects": (2,)}, Target("/a", projects=frozenset({3})), False),
        ({"scope": CHOSEN, "repositories": ("/a",)}, Target("/a"), True),
        ({"scope": CHOSEN, "repositories": ("/a",)}, Target("/b"), False),
        ({"scope": CHOSEN}, Target(""), False),
        ({"scope": EVERYWHERE, "on": False}, Target("/a"), False),
        ({"scope": EVERYWHERE, "words": ()}, Target("/a"), False),
        ({"scope": EVERYWHERE, "mode": EXPRESSION, "words": ("(",)}, Target("/a"), False),
    ),
)
def test_where_the_words_count(group, target, counts):
    made = replace(GROUP, **group)
    assert counts_for(made, target) is counts
    assert bool(guard_for([made], target)) is counts


def test_lists_come_back():
    group = WordGroup(
        "x",
        ("a", "b"),
        WHOLE,
        True,
        CHOSEN,
        ("o",),
        (1,),
        ("/r",),
        ("c",),
        "*.x",
        False,
        False,
        False,
    )
    assert load(json.loads(json.dumps([group.dump()]))) == (group,)
    assert load(None) == () and load([3, {"name": 4}]) == ()
    assert load([{"name": "", "words": ["a", 3, " a ", ""], "mode": "x"}]) == (
        WordGroup("Private", ("a",)),
    )


@pytest.mark.parametrize(
    ("group", "problem"),
    (
        (WordGroup("x", ("(",), EXPRESSION), "("),
        (WordGroup("x", ("a*",), EXPRESSION), "Fits everything"),
        (WordGroup("x", ("--",)), "A word without letters"),
        (WordGroup("x", ("ok",)), ""),
    ),
)
def test_a_list_that_cannot_work(group, problem):
    assert group.problem().startswith(problem) and bool(group.problem()) == bool(problem)


class Server:
    """Says whether a repository is public, and counts the questions."""

    def __init__(self, *public):
        self.public, self.asked, self.reached = set(public), [], True

    def is_public(self, url):
        self.asked.append(url)
        return url in self.public if self.reached else None


def test_a_server_is_asked_once(monkeypatch):
    server = Server(OPEN)
    known = Visibility(server)
    assert known.of(OPEN) is True and known.of("git@github.com:ada/tool") is True
    assert server.asked == [OPEN]
    server.public.clear()
    monkeypatch.setattr(protection, "REMEMBERED", -1.0)
    assert known.of(OPEN) is False
    # the last answer is better than none
    server.reached = False
    assert known.of(OPEN) is False and known.of("https://x.invalid/a/b") is None
    assert known.of("/srv/app") is None


@pytest.fixture
def secured(engine, repo, monkeypatch):
    """A repository with a server that is public or not."""
    server = Server()
    monkeypatch.setattr(engine.visibility, "_wire", server)
    run(repo, "remote", "add", "origin", OPEN)
    return server


def wanted(**more) -> Protection:
    return Protection(groups=(replace(GROUP, scope=PUBLIC, **more),))


def harbor_patch(repo) -> Patch:
    def change():
        (repo / "hello.cpp").write_text("int main() {\n    return 2; // like BlueHarbor\n}\n")

    return Patch.parse(make_patch(repo, change), "harbor.patch")


def test_a_patch_for_a_public_repository(engine, repo, secured):
    review = engine.review(repo, harbor_patch(repo))
    assert engine.leaks_in_patch(review, wanted()) == (), "it is private"
    secured.public.add(OPEN)
    engine.visibility._known.clear()
    (leak,) = engine.leaks_in_patch(review, wanted())
    assert (leak.place, leak.shown) == ("hello.cpp:2", "BlueHarbor")
    secured.asked.clear()
    engine.visibility._known.clear()
    assert engine.leaks_in_patch(review, wanted(owners=("ada",))) == ()
    assert not secured.asked, "the owner decides it, so nobody has to be asked"
    assert engine.leaks_in_patch(review, Protection()) == ()


def test_a_second_server_counts_too(engine, repo, secured):
    """Pushed to a private one and to a public one."""
    run(repo, "remote", "add", "mirror", "https://github.com/else/mirror")
    secured.public.add("https://github.com/else/mirror")
    review = engine.review(repo, harbor_patch(repo))
    assert len(engine.leaks_in_patch(review, wanted())) == 1
    assert set(engine.remotes(repo)) == {OPEN, "https://github.com/else/mirror"}


def test_addresses_when_git_has_to_be_asked(engine, repo):
    run(repo, "remote", "add", "origin", OPEN)
    run(repo, "config", "include.path", "../other")
    assert engine.remotes(repo) == (OPEN,)
    run(repo, "config", "remote.origin.pushurl", "https://github.com/else/b")
    assert "https://github.com/else/b" in engine.remotes(repo)


def test_a_commit_and_a_push(engine, repo, secured, tmp_path):
    secured.public.add(OPEN)
    review = engine.review(repo, harbor_patch(repo))
    engine.apply(review)
    plan = engine.commit_plan(review)
    places = [leak.place for leak in engine.leaks_in_commit(plan, "Port blue-harbor", wanted())]
    assert places == ["hello.cpp:2", f"{MESSAGE}:1"]
    run(repo, "config", "user.name", "Blue Harbor")
    places = [leak.place for leak in engine.leaks_in_commit(plan, "Port it", wanted())]
    assert places == ["hello.cpp:2", f"{AUTHOR}:1"]

    server = tmp_path / "server.git"
    run(tmp_path, "init", "-q", "--bare", str(server))
    branch = run(repo, "branch", "--show-current").decode().strip()
    run(repo, "push", "-q", str(server), branch)
    run(repo, "config", "remote.origin.url", str(server))
    run(repo, "fetch", "-q")
    run(repo, "branch", "-u", f"origin/{branch}")
    run(repo, "mv", "hello.cpp", "harbor_blue_harbor.cpp")
    run(repo, "commit", "-qam", "Port blue-harbor")
    _, leaks = engine.leaks_in_push(repo, branch, wanted())
    assert {leak.path for leak in leaks} == {"harbor_blue_harbor.cpp", MESSAGE, AUTHOR}
    assert all(leak.commit for leak in leaks)


def test_nothing_is_looked_up_without_words(engine, repo, secured):
    assert not Protection(False).ready(engine, repo).words
    assert Protection() and not Protection(False)
    assert not secured.asked


def test_the_words_are_in_no_log(engine, repo, secured, caplog):
    secured.reached = False
    caplog.set_level(0)
    engine.leaks_in_patch(engine.review(repo, harbor_patch(repo)), wanted())
    assert "harbor" not in caplog.text.casefold()
    assert "harbor" not in repr(wanted()).casefold()


def test_a_file_named_config_is_not_taken_for_the_settings(engine, repo):
    """It was, and then the repository had no server and no word was private in it."""
    run(repo, "remote", "add", "origin", "https://github.com/harbor/hub")
    (repo / "config").write_text("[window]\nwidth = 3\n")
    assert remotes(engine.git, repo) == ("https://github.com/harbor/hub",)
