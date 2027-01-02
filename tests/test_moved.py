"""Code that only moved, in one file and between two."""

import time

import pytest
from review_samples import changed

from flowcodr import moved
from flowcodr.moved import Moves, Place, find, runs

BLOCK = "    int total = 0;\n    for (auto& item : items)\n\n        total += item.weight;\n    return total;\n"
HEAD, TAIL = "int a;\nint b;\nint c;\nint d;\n", "int w;\nint x;\nint y;\nint z;\n"


def test_from_one_file_to_another():
    source = changed(HEAD + BLOCK + TAIL, HEAD + TAIL, "a.cpp")
    target = changed("void f() {\n}\n", f"void f() {{\n{BLOCK}}}\n", "b.cpp")
    first, second = find([source, target], Moves())
    assert first[0] == {n: Place(1, n - 3) for n in range(5, 10)} and first[1] == {}
    assert second[1] == {n: Place(0, n + 3) for n in range(2, 7)} and second[0] == {}


def test_inside_of_a_file():
    change = changed(BLOCK + HEAD + TAIL, HEAD + TAIL + BLOCK)
    ((gone, come),) = find([change], Moves())
    # Git writes it as whichever side is shorter, and both ends belong to each other
    assert len(gone) == len(come) >= 5
    for line, place in gone.items():
        assert come[place.line] == Place(0, line)


def test_with_another_indentation():
    inner = "".join(f"    {line}\n" if line else "\n" for line in BLOCK.split("\n")[:-1])
    change = changed(HEAD + BLOCK + TAIL, f"{HEAD}if (ready) {{\n{inner}}}\n{TAIL}")
    ((gone, come),) = find([change], Moves())
    assert len(come) >= 4, "only the condition around it is new"
    ((gone, come),) = find([change], Moves(indented=False))
    assert gone == come == {}


@pytest.mark.parametrize(
    ("block", "lines"),
    (
        # too few lines, and lines that are everywhere
        ("    int total = count_everything(items);\n    return total;\n", 3),
        ("    }\n}\n\n    }\n}\n", 1),
        (BLOCK, 5),
    ),
)
def test_what_is_too_little(block, lines):
    change = changed(HEAD + block + TAIL, HEAD + TAIL)
    other = changed(HEAD, HEAD + block, "b.cpp")
    assert all(found == ({}, {}) for found in find([change, other], Moves(lines=lines)))


def test_the_longest_copy_counts():
    short = "".join(BLOCK.splitlines(True)[:4])
    change = changed(HEAD + short + TAIL + BLOCK, HEAD + TAIL, "a.cpp")
    target = changed("", BLOCK, "b.cpp")
    come = find([change, target], Moves())[1][1]
    assert {place.line for place in come.values()} == set(range(13, 18))


def test_switched_off_or_far_too_much(monkeypatch):
    change = changed(BLOCK + HEAD + TAIL, HEAD + TAIL + BLOCK)
    assert find([change], Moves(on=False)) == [({}, {})]
    monkeypatch.setattr(moved, "MAX_LINES", 3)
    assert find([change], Moves()) == [({}, {})]


def test_the_same_line_thousands_of_times_is_no_problem():
    line = "    values.push_back(next_value_of_the_table());\n"
    before = changed(line * 6000, "int a;\n", "a.cpp")
    after = changed("", (line * 40 + "int b;\n") * 150, "b.cpp")
    started = time.perf_counter()
    found = find([before, after], Moves())
    assert time.perf_counter() - started < 3 and found[1][1]


def test_blocks_of_lines():
    lines = {3: Place(1, 7), 4: Place(1, 8), 5: Place(2, 1), 9: Place(2, 5)}
    assert runs(lines) == [(3, 4, Place(1, 7)), (5, 5, Place(2, 1)), (9, 9, Place(2, 5))]


def test_wishes_come_back():
    wishes = Moves(False, 7, False, True)
    assert Moves.load(wishes.dump()) == wishes
    assert Moves.load({"lines": 400, "on": 1}).lines == 10 and Moves.load("x") == Moves()
