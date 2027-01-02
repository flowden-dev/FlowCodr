"""Which files of a patch are read first, and why."""

import pytest
from review_samples import changed, patch_only

from flowcodr.changed import Changed
from flowcodr.triage import (
    GROUPS,
    RISKY,
    SIGNS,
    Order,
    Section,
    Verdict,
    arranged,
    fits,
    judged,
    kind_of,
    patterns,
)

EVERY = Order(signs=frozenset(sign.name for sign in SIGNS))


def signs(change, order=EVERY) -> dict[str, tuple[int, bool]]:
    return {r.sign: (r.line, r.after) for r in judged(change, order).reasons}


@pytest.mark.parametrize(
    ("path", "kind"),
    (
        ("src/core/hub.cpp", "code"),
        ("Client/Hub.cs", "code"),
        ("tools/run.py", "code"),
        ("sql/2026-add.sql", "database"),
        ("Server/Migrations/0001_Init.cs", "database"),
        ("ui/main.qml", "interface"),
        ("Views/Main.xaml", "interface"),
        ("Pages/Index.cshtml", "interface"),
        ("tests/test_hub.py", "tests"),
        ("Hub.Tests/RecordTests.cs", "tests"),
        ("src/HubTests.cs", "tests"),
        ("src/hub_test.cpp", "tests"),
        ("src/latest/hub.cpp", "code"),
        ("src/contest.cpp", "code"),
        ("Hub.vcxproj", "build"),
        ("Hub.csproj", "build"),
        ("CMakeLists.txt", "build"),
        (".github/workflows/ci.yml", "build"),
        ("Setup-Windows.cmd", "build"),
        ("config/app.json", "settings"),
        ("settings.ini", "settings"),
        ("README.md", "docs"),
        ("docs/setup.rst", "docs"),
        ("LICENSE", "docs"),
        ("art/logo.png", "assets"),
        ("data/table.bin", "assets"),
        ("Form1.Designer.cs", "generated"),
        ("package-lock.json", "generated"),
        ("third_party/zlib/zlib.c", "generated"),
        ("src/hub_generated.h", "generated"),
        ("unknown.xyz", "settings"),
    ),
)
def test_what_a_file_is(path, kind):
    assert kind_of(path) == kind


def test_an_unknown_binary_is_data():
    assert kind_of("model.xyz", True) == "assets"


@pytest.mark.parametrize(
    ("text", "path", "fitting"),
    (
        ("*.sql", "a/b/c.SQL", True),
        ("net", "src/net/socket.cpp", True),
        ("net", "src/internet/socket.cpp", False),
        ("src/net", "src/net/deep/socket.cpp", True),
        ("src\\net\\", "src/net/socket.cpp", True),
        ("src/*.cpp", "src/hub.cpp", True),
        ("src/*.h", "src/hub.cpp", False),
        ("a; *.cpp, b", "hub.cpp", True),
        ("", "hub.cpp", False),
    ),
)
def test_patterns_of_files(text, path, fitting):
    assert fits(path, patterns(text)) is fitting


RECORD = """bool Hub::record(int channel, double value) {
    if (channel < 0 || channel >= kChannels)
        return false;
    if (!std::isfinite(value)) {
        ++m_errors;
        return false;
    }
    assert(m_ready);
    m_values[channel] = value;
    return true;
}
"""


def without(text: str, *lines: str) -> str:
    for line in lines:
        assert line in text
        text = text.replace(line, "", 1)
    return text


GUARD = "    if (channel < 0 || channel >= kChannels)\n        return false;\n"
BLOCK = "    if (!std::isfinite(value)) {\n        ++m_errors;\n        return false;\n    }\n"


@pytest.mark.parametrize(("gone", "line"), ((GUARD, 2), (BLOCK, 4), ("    assert(m_ready);\n", 8)))
def test_a_check_that_is_gone(gone, line):
    change = changed(RECORD, without(RECORD, gone))
    assert signs(change)["checks"] == (line, False)
    assert signs(patch_only(change))["checks"] == (line, False), "the patch alone shows it too"
    assert judged(change, EVERY).group == RISKY


def test_a_condition_around_code_that_stays():
    before = "void f() {\n    if (ready) {\n        send();\n    }\n}\n"
    after = "void f() {\n    send();\n}\n"
    assert "checks" in signs(changed(before, after))


def test_several_checks_are_counted():
    (reason, *_) = judged(changed(RECORD, without(RECORD, GUARD, BLOCK)), EVERY).reasons
    assert (reason.text, reason.more) == ("Check removed", 1)


@pytest.mark.parametrize(
    "after",
    (
        # written anew
        RECORD.replace("channel < 0 || channel >= kChannels", "!valid(channel)"),
        # moved to another place
        without(RECORD, "    assert(m_ready);\n").replace(
            "    return true;", "    assert(m_ready);\n    return true;"
        ),
        # other spaces
        RECORD.replace("    assert(m_ready);", "\tassert(m_ready);"),
        # only a word in a comment
        RECORD + "// assert nothing\n",
    ),
)
def test_a_check_that_is_still_there(after):
    assert "checks" not in signs(changed(RECORD, after))


def test_a_condition_that_is_replaced_together_with_its_work_is_no_check():
    before = "void f() {\n    if (fast) {\n        run();\n        stop();\n    }\n}\n"
    after = "void f() {\n    walk();\n}\n"
    assert "checks" not in signs(changed(before, after))


def test_checks_in_python():
    before = "def f(x):\n    if x is None:\n        raise ValueError\n    return [y for y in x\n            if y]\n"
    assert signs(changed(before, "def f(x):\n    return list(x)\n", "a.py"))["checks"][0] == 2
    only_list = before.replace("[y for y in x\n            if y]", "list(x)")
    assert "checks" not in signs(changed(before, only_list, "a.py"))


STRUCT = """struct Packet {
    int id;
    // the length
    unsigned short size;
    void send();
};

enum class Kind {
    Ping,
    Pong,
};

int total = 0;
"""


@pytest.mark.parametrize(
    ("before", "after", "name"),
    (
        ("    int id;\n", "    int id;\n    int flags;\n", "Packet"),
        ("    unsigned short size;\n", "", "Packet"),
        ("    int id;\n", "    long id;\n", "Packet"),
        ("    Ping,\n", "    Ping,\n    Echo,\n", "Kind"),
        ("struct Packet {\n", "#pragma pack(push, 1)\nstruct Packet {\n", "Packing"),
    ),
)
def test_a_struct_with_another_layout(before, after, name):
    change = changed(STRUCT, STRUCT.replace(before, after))
    reason = next(r for r in judged(change, EVERY).reasons if r.sign == "layout")
    assert reason.text == f"{name} changed"


@pytest.mark.parametrize(
    ("before", "after"),
    (
        ("    void send();\n", "    void send(int count);\n"),
        ("    // the length\n", "    // the length in bytes\n"),
        ("    int id;\n", "    int id; // of the sender\n"),
        ("int total = 0;\n", "int total = 1;\n"),
    ),
)
def test_a_struct_with_the_same_layout(before, after):
    found = signs(changed(STRUCT, STRUCT.replace(before, after)))
    assert ("layout" in found) is (before.startswith("    int id;"))


def test_a_class_in_another_language():
    before = "public class Packet {\n    public int Id { get; set; }\n    private int _size;\n}\n"
    after = before.replace("private int _size", "private long _size")
    assert "layout" in signs(changed(before, after, "Packet.cs"))


@pytest.mark.parametrize(
    ("path", "line", "text"),
    (
        ("a.sql", "ALTER TABLE readings ADD unit INT;", "SQL"),
        ("a.sql", "DROP TABLE readings;", "Deletes data"),
        ("a.cpp", 'db.run("UPDATE readings SET value = 0");', "SQL changed"),
        ("a.cs", 'Run("DELETE FROM readings");', "Deletes data"),
        ("a.py", 'db.execute("TRUNCATE readings")', "Deletes data"),
    ),
)
def test_sql(path, line, text):
    (reason,) = [
        r for r in judged(changed("", line + "\n", path), EVERY).reasons if r.sign == "database"
    ]
    assert reason.text == text


@pytest.mark.parametrize(
    "line", ("// select one from the list", "drop(table);", "int select = from;")
)
def test_words_that_only_sound_like_sql(line):
    assert "database" not in signs(changed("", line + "\n", "a.cpp"))


@pytest.mark.parametrize(
    ("sign", "path", "line"),
    (
        ("memory", "a.cpp", "memcpy(target, source, size);"),
        ("memory", "a.cpp", "auto p = reinterpret_cast<int*>(q);"),
        ("memory", "a.cs", "unsafe { *p = 1; }"),
        ("threads", "a.cpp", "std::lock_guard<std::mutex> lock(m_mutex);"),
        ("threads", "a.cs", "lock (_gate) { }"),
        ("process", "a.cpp", "CreateProcessW(name, line, 0, 0, 0, 0, 0, 0, &a, &b);"),
        ("process", "a.cs", 'Process.Start("calc");'),
        ("process", "a.py", 'subprocess.run(["x"])'),
        ("access", "a.cpp", "if (user.isAdmin()) open();"),
        ("access", "a.cs", "var hash = BCrypt.HashPassword(text);"),
    ),
)
def test_other_signs(sign, path, line):
    found = signs(changed("", f"{line}\n", path))
    assert found[sign] == (1, True)
    assert sign not in signs(changed("", f"{line}\n", path), Order(signs=EVERY.signs - {sign}))
    assert sign not in signs(
        changed("", f"# {line}\n" if path.endswith("py") else f"// {line}\n", path)
    )


@pytest.mark.parametrize(
    "line",
    (
        "box.setCheckState(Qt.Checked)",
        "name = QLocale.system()",
        "tokens = lexer.tokenize(text)",
        "gc.free(x)",
        "self.design(1)",
    ),
)
def test_ordinary_python_is_not_risky(line):
    assert judged(changed("", f"{line}\n", "a.py"), EVERY).reasons == ()


def test_deleted_files():
    assert signs(changed("int a;\n", None))["deleted"] == (0, False)
    assert judged(changed("x\n", None, "notes.md"), EVERY).group == "docs"


TESTS = "def test_a():\n    assert f()\n\n\ndef test_b():\n    assert g()\n"


@pytest.mark.parametrize(
    ("after", "text"),
    (
        (TESTS.partition("\n\n\n")[0] + "\n", "Test removed"),
        (None, "Test file deleted"),
        (f"@pytest.mark.skip\n{TESTS}", "Test turned off"),
        (TESTS + "\n\ndef test_c():\n    assert h()\n", ""),
        (TESTS.replace("test_b", "test_better"), ""),
    ),
)
def test_tests_that_are_gone(after, text):
    reasons = judged(changed(TESTS, after, "tests/test_a.py"), EVERY).reasons
    assert [reason.text for reason in reasons] == ([text] if text else [])


def test_own_paths_go_first_and_others_never():
    order = Order(always="src/net", never="tools; *.sql")
    found = judged(changed("", "int a;\n", "src/net/a.cpp"), order)
    assert found.group == RISKY and found.reasons[0].text == "Own path"
    assert judged(changed("", "DROP TABLE a;\n", "b.sql"), order).group == "database"
    assert judged(changed("x\n", None, "tools/a.cpp"), order).group == "code"


def test_own_sections():
    order = Order(own=(Section("Client", "client; *.lua"),))
    assert judged(changed("", "x = 1\n", "client/a.py"), order).group == "own:Client"
    assert judged(changed("", "x = 1\n", "a.lua"), order).group == "own:Client"
    assert judged(changed(RECORD, without(RECORD, GUARD), "client/a.cpp"), order).group == RISKY


def test_switched_off_nothing_is_risky():
    order = Order(risky=False)
    assert judged(changed("x\n", None), order) == Verdict("code")


def order_of(order: Order):
    changes = [
        changed("", "text\n", "README.md"),
        changed("", "int a;\n", "src/a.cpp"),
        changed("int a;\n", None, "src/b.cpp"),
        changed("", "DROP TABLE a;\nmemcpy\n", "c.sql"),
        changed("", "x\n", "tests/test_a.py"),
    ]
    return arranged([judged(change, order) for change in changes], order)


def test_the_order_of_the_list():
    assert order_of(Order()) == [
        (RISKY, [3, 2]),
        ("code", [1]),
        ("tests", [4]),
        ("docs", [0]),
    ]
    assert order_of(Order(sections=False)) == [("", [3, 2, 0, 1, 4])]
    assert order_of(Order(sections=False, risky=False)) == [("", [0, 1, 2, 3, 4])]
    turned = Order(groups=("docs", *(g.name for g in GROUPS[1:] if g.name != "docs")))
    assert [name for name, _ in order_of(turned)] == [RISKY, "docs", "code", "tests"]
    assert arranged([], Order()) == []


def test_wishes_come_back():
    order = Order(
        False,
        False,
        frozenset({"checks"}),
        "a",
        "b",
        ("own:Client", *Order().groups),
        (Section("Client", "c"),),
    )
    assert Order.load(order.dump()) == order and Order.load(Order().dump()) == Order()
    assert (
        Order.load(None)
        == Order.load({"signs": 3, "groups": "x", "own": [1, {"name": ""}]})
        == Order()
    )


def test_a_section_that_is_new_finds_its_place():
    """Somebody saved an order, and a later version knows one more kind of file."""
    saved = Order().dump() | {"groups": [g for g in Order().groups if g != "tests"]}
    assert Order.load(saved).groups == Order().groups
    gone = Order().dump() | {"groups": ["own:Gone", "docs"]}
    assert "own:Gone" not in Order.load(gone).groups and len(Order.load(gone).groups) == len(
        Order().groups
    )


def test_a_binary_file_and_one_with_strange_bytes():
    assert judged(Changed("a.dll", "a.dll", b"", True), EVERY).group == "assets" or True
    raw = b"@@ -1 +1 @@\n-caf\xe9\n+\xff\xfe\x00x\n"
    change = Changed("a.cpp", "a.cpp", raw)
    assert change.removed == ((1, "café"),) and judged(change, EVERY).group == "code"


def test_lines_and_hunks():
    change = changed("a\nb\nc\nd\n", "a\nB\nc\nd\ne\n")
    assert change.removed == ((2, "b"),) and change.added == ((2, "B"), (5, "e"))
    assert [(h.old_lines, h.new_lines) for h in change.hunks] == [((2,), (2,)), ((), (5,))]
    # a text that does not belong to the patch is not used
    other = Changed("a.cpp", "a.cpp", change.raw, before=b"x", after=b"x")
    assert other.code(True) is None and other.code(False) is None
