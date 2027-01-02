"""The rules of the user: what they find, and above all what they leave alone."""

from dataclasses import replace

import pytest
from review_samples import changed, patch_only

from flowcodr.rules import (
    ANYWHERE,
    CODE,
    COMMENTS,
    CSHARP,
    EVERYWHERE,
    HINT,
    LOCALS,
    PRESETS,
    PROJECT,
    REPOSITORY,
    STRINGS,
    TEXT,
    Rule,
    check,
    for_repository,
    load,
    standard,
    tried,
)

PRESET = {rule.name: rule for rule in PRESETS}


def marked(rule: Rule, code: str) -> list[str]:
    """The characters that a rule points at."""
    rows = code.split("\n")
    return [rows[f.line - 1][f.start : f.start + f.length] for f in tried(rule, code)]


@pytest.mark.parametrize(
    ("line", "found"),
    (
        ("// keep the value; the reset clears it", "value;"),
        ("int a; // the first one; then the second one", "one;"),
        ("/* stays open; nobody closes it */", "open;"),
        ("// see std::move; it is cheap", "move;"),
        ('// called "main"; the name is fixed', 'main";'),
        ("// int first; int second", ""),
        ("// return value; done", ""),
        ("// value = other; next", ""),
        ("// run(); stop();", ""),
        ("// ends here;", ""),
        ('log("one; two");', ""),
        ("for (int i = 0; i < n; ++i)", ""),
        ("// http://a.example/b;c", ""),
    ),
)
def test_semicolon_in_a_comment(line, found):
    assert marked(PRESET["Semicolon in comment"], line) == ([found] if found else [])


def inside(line: str) -> str:
    return f"void f() {{\n    {line}\n}}"


@pytest.mark.parametrize(
    "line",
    (
        "const bool ready = true;",
        "const DWORD size = 4;",
        "const uint64_t key{1};",
        "const unsigned int count(3);",
        "static const int kind = 1;",
        "const size_t n = v.size(); // why",
        "const unsigned char c = 1;",
    ),
)
def test_pointless_const(line):
    assert len(marked(PRESET["Pointless const"], inside(line))) == 1


@pytest.mark.parametrize(
    "line",
    (
        "const char* name = other;",
        "const auto& item = list[0];",
        "const std::string text = other;",
        "constexpr int size = 4;",
        "for (const int value : values) run(value);",
        "run(static_cast<const int>(value));",
        "// const int size = 4;",
        'log("const int size = 4;");',
        "const int sizes[2] = {1, 2};",
    ),
)
def test_const_that_has_a_use(line):
    assert marked(PRESET["Pointless const"], inside(line)) == []


def test_const_outside_of_functions_stays():
    code = (
        "const int LIMIT = 4;\nstruct A {\n    const int size = 1;\n    int f(const int a);\n};\n"
    )
    assert marked(PRESET["Pointless const"], code) == []


@pytest.mark.parametrize(
    ("name", "code", "count"),
    (
        ("Open task", "// TODO later\nint todo; // done", 1),
        ("Debug output", 'printf("x");\nstd::cout << 1;\nsprintf(a, "x");', 2),
        ("Using namespace in header", "using namespace std;\nusing std::string;", 1),
        ("NULL instead of nullptr", 'p = NULL; // NULL\nNULLABLE;\n"NULL";', 1),
        ("C cast", "int a = (int)b;\nsizeof(int) * b;\nvoid f(int);", 1),
        ("Bare except", "try { } catch (...) { }\ntry { } catch (const E& e) { }", 1),
        (
            "Async void",
            "async void Run() { }\nasync Task Go() { }\nasync void On(EventArgs e) { }",
            1,
        ),
        ("Blocking wait", "var a = Load().Result;\nLoad().Wait();\nvar Result = 1;", 2),
        ("Long line", "x" * 121 + "\n" + "y" * 120, 1),
        ("Trailing spaces", "int a;  \nint b;\n   ", 1),
        ("Tab in indentation", "\tint a;\n    int b;\n  \tint c;", 2),
        ("Dash in text", "one \N{EN DASH} two\none - two", 1),
    ),
)
def test_every_other_preset(name, code, count):
    assert len(marked(PRESET[name], code)) == count


def test_presets_are_complete():
    assert all(not rule.problem() for rule in PRESETS)
    assert len(PRESET) == len(PRESETS)
    assert {rule.name for rule in standard()} == {"Semicolon in comment", "Pointless const"}


PARTS = 'int name = 1; // name one\nlog("name two");\nint name() { return name; }\n'


@pytest.mark.parametrize(
    ("where", "lines"), ((ANYWHERE, [1, 2, 3]), (CODE, [1, 3]), (COMMENTS, [1]), (STRINGS, [2]))
)
def test_which_part_of_the_code(where, lines):
    rule = Rule("Name", "name", where=where, kind=TEXT)
    assert [f.line for f in tried(rule, PARTS)] == lines


def test_a_place_is_the_place_in_the_file():
    rule = Rule("Name", "name", where=COMMENTS, kind=TEXT)
    (finding,) = tried(rule, PARTS)
    assert PARTS[finding.start : finding.start + finding.length] == "name"
    assert PARTS[finding.start - 3 : finding.start] == "// "


def test_case_and_exceptions():
    rule = Rule("Word", "Hub", kind=TEXT)
    assert len(tried(rule, "Hub a;\nhub b;")) == 1
    assert len(tried(replace(rule, case=False), "Hub a;\nhub b;")) == 2
    assert len(tried(replace(rule, case=False, unless="^hub"), "HUB a;\nx hub;")) == 1
    # a text is a text and no expression
    assert len(tried(Rule("Dot", "a.b", kind=TEXT), "a.b;\naxb;")) == 1


def test_only_new_lines_or_the_whole_file():
    before = "// one; two\nint a;\nint b;\nint c;\nint d;\n"
    change = changed(before, before.replace("int d;", "int d; // three; four"))
    rule = PRESET["Semicolon in comment"]
    assert [f.line for f in check(change, [rule])] == [5]
    assert [f.line for f in check(change, [replace(rule, new_only=False)])] == [1, 5]


def test_a_comment_that_begins_above_the_patch():
    """Only the whole file shows that the new line is inside of a comment."""
    before = "/*\n" + "words\n" * 9 + "*/\n"
    change = changed(before, before.replace("words\n*/", "one thing; another\n*/"))
    assert len(check(change, [PRESET["Semicolon in comment"]])) == 1
    # without the file it is not known, so nothing is claimed
    assert check(patch_only(change), [PRESET["Semicolon in comment"]]) == []
    assert len(check(patch_only(change), [Rule("x", "thing", where=ANYWHERE, kind=TEXT)])) == 1


def test_which_files():
    rule = Rule("Name", "name", "*.cs; client", ANYWHERE, TEXT)
    for path, count in (("a.cs", 1), ("client/a.cpp", 1), ("a.cpp", 0)):
        assert len(check(changed("", "name\n", path), [rule])) == count
    assert len(check(changed("", "name\n", "x.y"), [replace(rule, files="")])) == 1


def test_deleted_files_and_endless_lines(monkeypatch):
    rule = Rule("Name", "name", "*", ANYWHERE, TEXT)
    assert check(changed("name\n", None), [rule]) == []
    assert check(changed("", "name" * 2000 + "\n"), [rule]) == []
    monkeypatch.setattr("flowcodr.rules.MOST", 3)
    assert len(check(changed("", "name\n" * 10), [rule])) == 3


def test_findings_are_in_the_order_of_the_file():
    rules = [Rule("b", "b", "*", ANYWHERE, TEXT), Rule("a", "a", "*", ANYWHERE, TEXT, level=HINT)]
    found = check(changed("", "b a\na\nb\n"), rules)
    assert [(f.line, f.rule) for f in found] == [(1, "b"), (1, "a"), (2, "a"), (3, "b")]
    assert found[0].words == "b" and replace(found[0], advice="c").words == "b: c"


@pytest.mark.parametrize(
    ("rule", "problem"),
    (
        (Rule("x", "("), "Missing )"),
        (Rule("x", ""), "Empty"),
        (Rule("x", "a*"), "Fits every line"),
        (Rule("x", "a", unless="["), "Unterminated"),
        (Rule("x", "(", kind=TEXT), ""),
    ),
)
def test_a_rule_that_cannot_work(rule, problem):
    assert rule.problem().startswith(problem) and bool(rule.problem()) == bool(problem)
    assert bool(for_repository([rule], "", ())) != bool(problem)


def test_where_a_rule_counts(tmp_path):
    here, there = str(tmp_path / "a"), str(tmp_path / "b")
    every = Rule("every", "a", scope=EVERYWHERE)
    project = Rule("project", "a", scope=f"{PROJECT}3")
    single = Rule("single", "a", scope=f"{REPOSITORY}{here}")
    off = Rule("off", "a", on=False)
    rules = [every, project, single, off]
    assert [r.name for r in for_repository(rules, here, (3,))] == ["every", "project", "single"]
    assert [r.name for r in for_repository(rules, there, (4,))] == ["every"]
    assert [r.name for r in for_repository(rules, "", ())] == ["every"]


def test_rules_come_back():
    rule = Rule("x", "a", CSHARP, LOCALS, TEXT, False, HINT, "b", "c", False, False, "project:3")
    assert load([rule.dump()]) == (rule,)
    assert load(None) == standard() and load([]) == ()
    broken = [3, {"name": "x"}, {"pattern": "x"}, {"name": "x", "pattern": "a", "where": "moon"}]
    assert load(broken) == (Rule("x", "a"),)


@pytest.mark.parametrize(
    "expression",
    (r"(a+)+$", r"(?:\w+\s*)+;", r"(?:a+|b+)*c", r"x(?:(?:\d+)*)+y"),
)
def test_an_expression_that_never_ends_is_refused(expression):
    """With a long line that does not fit, Python would try for years, and the window with it."""
    assert Rule("x", expression).problem() == "Can take forever"


@pytest.mark.parametrize(
    "expression",
    (r"(?:\w+,)+x", r"(?:\w+\s*)+", r"\w+\s*=\s*\w+;", r"(?:ab)*c", r"(?:\s*\w){2}x", r"(\d+)?\.x"),
)
def test_other_repeats_are_fine(expression):
    assert Rule("x", expression).problem() in ("", "Fits every line")


def test_all_presets_can_be_used():
    assert [rule.name for rule in PRESETS if rule.problem()] == []
