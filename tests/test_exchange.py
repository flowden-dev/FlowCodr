"""Rules and private words as files: what goes out comes back, and a foreign file does no harm."""

import json
from dataclasses import replace

import pytest

from flowcodr import exchange
from flowcodr.exchange import RULES, WORDS, Places, Unreadable, load, merged, save
from flowcodr.rules import EVERYWHERE, Rule
from flowcodr.words import CHOSEN, PUBLIC, TEXT, WordGroup
from flowcodr.words import EVERYWHERE as ALL

HERE = Places(((3, "Blue Harbor"), (5, "Tools")), ("/code/sensor-hub", "/code/tide"))
# the same projects with other numbers, and only one of the repositories in another folder
THERE = Places(((1, "tools"), (9, "blue harbor")), ("D:/work/Sensor-Hub",))


def test_rules_find_their_places_on_another_computer(tmp_path):
    rules = [
        Rule("Everywhere", r"\bx\b", unless="y", advice="Use z", case=False),
        Rule("Project", "x", scope="project:3"),
        Rule("Repository", "x", scope="repository:/code/sensor-hub", on=False),
        Rule("Away", "x", scope="repository:/code/tide"),
        Rule("Gone", "x", scope="project:77"),
    ]
    path = tmp_path / "rules.json"
    save(path, RULES, rules, HERE)
    assert "/code" not in path.read_text(), "no folder of this computer leaves it"
    found, lost = load(path, RULES, THERE)
    assert found[0] == rules[0]
    assert [rule.scope for rule in found[1:]] == [
        "project:9",
        "repository:D:/work/Sensor-Hub",
        EVERYWHERE,
        EVERYWHERE,
    ]
    assert lost == 1 and not found[2].on
    assert load(path, RULES, HERE)[0][:4] == rules[:4]


def test_words_never_protect_less_than_before(tmp_path):
    groups = [
        WordGroup("Clients", ("Blue Harbor", "gull"), owners=("harbor-works",), skip="*.lock"),
        WordGroup("Both", ("a",), scope=CHOSEN, projects=(3,), repositories=("/code/tide",)),
        WordGroup("Away", ("10.0.0.1",), TEXT, scope=CHOSEN, repositories=("/code/tide",)),
    ]
    path = tmp_path / "words.json"
    save(path, WORDS, groups, HERE)
    found, lost = load(path, WORDS, THERE)
    assert found[0] == groups[0] and found[0].scope == PUBLIC
    assert found[1].projects == (9,) and found[1].repositories == () and found[1].scope == CHOSEN
    assert found[2].scope == ALL and lost == 1
    assert load(path, WORDS, HERE) == (groups, 0)


def test_a_plain_list_is_enough_for_words(tmp_path):
    path = tmp_path / "Clients.txt"
    path.write_bytes("\ufeffBlue Harbor\r\n\r\n  gull \r\nBlue Harbor\r\n".encode())
    assert load(path, WORDS, HERE) == ([WordGroup("Clients", ("Blue Harbor", "gull"))], 0)
    path.write_text("\n \n")
    with pytest.raises(Unreadable, match="empty"):
        load(path, WORDS, HERE)


@pytest.mark.parametrize(
    ("data", "words"),
    (
        (b"{", "no file with rules"),
        (b"[" * 100_000, "no file with rules"),
        (b"[]", "no file with rules"),
        (b'{"flowcodr": "private-words", "rules": []}', "no file with rules"),
        (b'{"flowcodr": "rules", "rules": {}}', "no file with rules"),
        (b'{"flowcodr": "rules", "rules": [3, {"name": "x"}]}', "No rules"),
        (b"\xff\xfe\x00", "no text file"),
    ),
)
def test_other_files_are_refused_in_words(tmp_path, data, words):
    path = tmp_path / "x.json"
    path.write_bytes(data)
    with pytest.raises(Unreadable, match=words):
        load(path, RULES, HERE)


def test_a_missing_or_huge_file(tmp_path, monkeypatch):
    with pytest.raises(Unreadable):
        load(tmp_path / "gone.json", RULES, HERE)
    path = tmp_path / "x.json"
    path.write_text("{}")
    monkeypatch.setattr(exchange, "LARGEST", 1)
    with pytest.raises(Unreadable, match="large"):
        load(path, RULES, HERE)


def test_damaged_entries_cost_only_themselves(tmp_path):
    path = tmp_path / "words.json"
    rows = [{"name": "A", "words": ["x"], "projects": "no", "scope": 3}, {"name": "B"}, None]
    path.write_text(json.dumps({"flowcodr": WORDS, WORDS: rows}))
    assert load(path, WORDS, HERE) == ([WordGroup("A", ("x",))], 0)


def test_the_same_name_is_the_same_entry():
    a, b, c = (Rule(name, "x") for name in "abc")
    newer = replace(b, name="B", pattern="y")
    result = merged([a, b], [a, newer, c])
    assert result.entries == (a, newer, c) and (result.added, result.replaced) == (1, 1)
    assert result.words() == "1 added, 1 replaced"
    assert result.words(2) == "1 added, 1 replaced, 2 now for all repositories"
    assert merged([a], [a]).words() == "Nothing new"
