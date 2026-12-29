"""What the card over a name shows."""

from itertools import starmap
from types import SimpleNamespace

import pytest

from flowcodr.engine import FileState, Review
from flowcodr.hover import short_doc
from flowcodr.lookup import Place, Workspace

HEADER = """#pragma once

namespace hub {

// what happens to a sample
enum class Outcome : uint8_t {
    None,
    Dropped,     // no room left
    Stored,      // waits for the next drain
    Refused = 1 << 4,
    Late,
};

/// Collects samples from every sensor.
class Hub : public Base {
    Q_OBJECT
public:
    explicit Hub(int size);
    bool full() const { return m_count == m_size; }
    /// Adds one sample.
    Outcome record(const Sample& sample, bool force = false);

private:
    int m_size = 0;
    int m_count = 0;   // samples waiting

    Mode m_mode;
};

struct Range { int first; int last; };
#define MAX_HUBS 32
#define MAX_RATE 60
constexpr int kLimit = 5;
}
"""
OLD_HEADER = (
    HEADER.replace("    Dropped,     // no room left\n", "")
    .replace(", bool force = false", "")
    .replace("int m_count = 0;", "short m_count = 0;")
)
SOURCE = """#include "hub.hpp"

namespace hub {

Outcome Hub::record(const Sample& sample, bool force)
{
    if (full())
        return Outcome::Refused;
    ++m_count;
    return Outcome::Stored;
}

void Hub::drain()
{
    int left = m_count;
    Outcome last = Outcome::Late;
    Range range;
    range.first = MAX_HUBS + kLimit;
    a(); b(); c();
    d(); e(); f();
    g(); h(); i();
    m_mode = other;
    done = true;
}
}
"""
PYTHON = '''class Hub(Base):
    """Collects samples."""

    limit = 5

    def record(self, name: str) -> int:
        """Count one more."""
        self.total += 1
        return self.total

    def drain(self):
        return self.record("x") + self.limit


hub = Hub()
'''


def state(path, text):
    return FileState(path, text.encode())


def review_of(root, before, after):
    return Review(None, SimpleNamespace(root=root), tuple(before), tuple(after), "", "")


@pytest.fixture
def look(tmp_path):
    after = {"src/hub.hpp": HEADER, "src/hub.cpp": SOURCE, "tools/hub.py": PYTHON}
    before = {**after, "src/hub.hpp": OLD_HEADER}
    review = review_of(tmp_path, starmap(state, before.items()), starmap(state, after.items()))
    git = SimpleNamespace(run=lambda *_: SimpleNamespace(code=1, stdout=b""))
    workspace = Workspace(git, review)

    def ask(needle, name, path="src/hub.cpp"):
        text = after[path]
        at = text.index(needle) + needle.index(name)
        place = Place(path, text.count("\n", 0, at) + 1, at - text.rfind("\n", 0, at) - 1)
        ask.uses = workspace.uses(place)
        return workspace.glance(place)

    return ask


def rows(found):
    return [text.split("//")[0].strip() for _, text in found.excerpt.rows]


def test_an_enum_value_has_its_class_number_and_neighbors(look):
    found = look("Outcome::Stored", "Stored")
    assert found.headline == "Outcome::Stored = 2"
    assert rows(found) == ["None,", "Dropped,", "Stored,", "Refused = 1 << 4,", "Late,"]
    assert (found.best.path, found.excerpt.focus) == ("src/hub.hpp", found.best.line)
    assert found.best.doc == "waits for the next drain"
    assert look.uses == "1 use in 1 file"


def test_a_new_value_above_moves_the_number(look):
    # the line of the value itself is not part of the patch
    found = look("Outcome::Stored", "Stored")
    assert not found.best.changed
    assert found.was == "Outcome::Stored = 1"
    added = {
        text.split("//")[0].strip() for n, text in found.excerpt.rows if n in found.excerpt.added
    }
    assert added == {"Dropped,"}
    # a value with a fixed number before it stays
    assert look("Outcome::Late", "Late").headline == "Outcome::Late = 17"
    assert look("Outcome::Late", "Late").was == ""


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ("A, B, C", 2),
        ("A = 0x10, B, C", 18),
        ("A = 5, B = A, C", 6),
        ("A = SIZE, B, C", None),
        ("A = f(1, 2), B, C", None),
        ("A = -3, B, C", -1),
        ("A = 1'000u, B, C", 1002),
        ("A = 010, B, C", 10),
    ],
)
def test_numbers_are_only_shown_when_they_are_certain(tmp_path, values, expected):
    text = f"enum Kind {{ {values} }};\n"
    review = review_of(tmp_path, (), [state("kind.h", text)])
    git = SimpleNamespace(run=lambda *_: SimpleNamespace(code=1, stdout=b""))
    found = Workspace(git, review).glance(Place("kind.h", 1, text.rindex("C")))
    assert found.headline == ("Kind::C" if expected is None else f"Kind::C = {expected}")


def test_a_short_function_shows_its_body_and_both_places(look):
    found = look("Hub::record", "record")
    assert found.headline == "Outcome Hub::record(const Sample& sample, bool force)"
    assert found.was == ""
    assert found.best.doc == "Adds one sample."
    assert rows(found)[0] == "if (full())" and len(rows(found)) == 4
    assert found.best.path == "src/hub.cpp" and found.other.path == "src/hub.hpp"
    assert found.more == 0
    assert rows(look("full())", "full")) == ["bool full() const { return m_count == m_size; }"]


def test_a_long_function_has_no_body(look):
    found = look("Hub::drain", "drain")
    assert found.excerpt is None
    assert found.headline == "void Hub::drain()"


def test_a_changed_declaration_shows_the_old_one(look):
    found = look("++m_count", "m_count")
    assert found.headline == "int Hub::m_count = 0"
    assert found.was == "short Hub::m_count = 0"
    # members of the same group, up to the empty line
    assert rows(found) == ["int m_size = 0;", "int m_count = 0;"]


def test_a_class_shows_its_members(look):
    found = look("Hub::record", "Hub")
    assert found.headline == "class Hub : public Base"
    assert found.best.doc == "Collects samples from every sensor."
    assert rows(found)[0] == "explicit Hub(int size);"
    assert "Mode m_mode;" in rows(found)
    assert not any("Q_OBJECT" in row or "public" in row for row in rows(found))
    assert rows(look("Range range", "Range")) == ["struct Range { int first; int last; };"]


def test_macros_and_constants_show_only_their_own_kind(look):
    assert rows(look("MAX_HUBS", "MAX_HUBS")) == ["#define MAX_HUBS 32", "#define MAX_RATE 60"]
    assert look("kLimit", "kLimit").excerpt is None


def test_a_local_name_is_one_line(look):
    found = look("int left", "left")
    assert found.headline == "int left = m_count"
    assert found.excerpt is None and found.other is None
    assert look.uses == "no uses"


def test_python(look):
    found = look("Hub()", "Hub", "tools/hub.py")
    assert found.best.doc == "Collects samples."
    assert rows(found) == ["limit = 5", "def record(self, name: str) -> int:", "def drain(self):"]
    found = look("self.record", "record", "tools/hub.py")
    assert found.headline == "def record(self, name: str) -> int"
    assert rows(found) == ["self.total += 1", "return self.total"]


def test_long_comments_are_cut():
    assert short_doc("one\ntwo") == "one\ntwo"
    assert short_doc("\n".join("abcdefgh")) == "a\nb\nc\nd\ne\nf …"
    assert len(short_doc("word " * 200)) <= 430
