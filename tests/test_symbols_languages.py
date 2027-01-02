"""What each language declares and how. One sample for each of them, with every name in it that a
reader may want to look up."""

import pytest

from flowcodr.symbols import CodeFile, is_keyword

CPP = """template <typename T, int N>
class [[nodiscard]] Box : public Base<T> {
public:
    Box& operator=(const Box& other);
    bool operator()(int a) const { return a; }
    explicit Box(int size) : m_size(size), m_items{} { m_size++; }
    enum class Kind { Small, Large = 4 } kind;
    struct { int x, y; } point;
    std::map<std::string, std::vector<int>> m_items;
    int m_size = 0, m_other{1};
    using Item = typename T::value_type;
    void (*callback)(int code);
};
typedef struct Pair { int first; } Pair2, *PairPtr;
typedef unsigned long Id;
extern "C" { int plain(void); }
namespace outer::inner {
#if defined(A)
int Hub<T>::count(int value) const noexcept {
#else
int Hub<T>::count(long value) {
#endif
    for (int i = 0, n = value; i < n; ++i) {
        auto [low, high] = pair;
        if (int k = low; k > 2) return k;
    }
    auto lambda = [&](int arg) { return arg + value; };
    try { lambda(3); } catch (const Problem& problem) { }
    Point spot(1, 2);
    return static_cast<int>(value);
}
}
#define LIMIT(x) ((x) * 2)
constexpr int kMax = 5;
int first(int a, int b = (3, 4));
"""
SHARP = '''using System;
namespace Hub.Core;
public record Point(int X, int Y);
public record struct Size<T>(T Width) where T : struct;
public class Box(string label, int depth = 2) : Base(label) { }
[Serializable, Obsolete("x")]
public partial class Reader<TItem> : IReader, IDisposable {
    private readonly Dictionary<string, List<int>> items = new();
    public int Count { get; private set; }
    public string Name => $"reader {items["a"].Count:D2} {(Count > 0 ? "some" : "none")}";
    public event EventHandler<int>? Changed;
    public int this[int index] => items.Count;
    public async Task<(int Code, string Text)> ReadAsync<TResult>(string path, int limit = 3) where TResult : class {
        foreach (var line in await File.ReadAllLinesAsync(path)) {
            if (int.TryParse(line, out var number)) Count += number;
        }
        int Local(int far) => far + limit;
        int Other(int near) { return near; }
        using var stream = File.Open(path);
        var text = @"c:\\temp ""quoted""";
        if (items is { Count: > 2 } found) return (Local(1), text);
        switch (stream) { case FileStream file when file.CanRead: break; }
        var (code, message) = Split();
        var big = from entry in items let size = entry.Size where size > 2 select entry;
        return (0, $@"{path}\\{limit}");
    }
    public delegate void Handler(object sender);
    enum Mode { Off, On }
}
'''
PYTHON = '''from os import path as place, sep
import numpy as np, json
LIMIT = 3
class Hub(Base):
    """doc"""
    size: int = 0
    def record(self, value, *rest, scale=1.0, **more) -> bool:
        """Keep a value."""
        total, count = value, 0
        for index, item in enumerate(rest): count += 1
        with open(place) as file, other() as second: pass
        try: pass
        except ValueError as problem: raise
        if (found := value) > 1: return found
        text = f"{value!r} {'a' if count else 'b'}"
        return [entry for entry in rest if entry]
    async def later(self): ...
def outer(a,
          b: dict[str, int] = {}):
    global LIMIT
    return a
'''
AUTOIT = """#include <File.au3>
Global Const $LIMIT = 5, $NAME = "x"
Func Record($value, ByRef $list, $scale = 1)
    Local $sum = 0
    For $i = 0 To 3
        $sum += $value * $scale
    Next
    Return $sum
EndFunc
"""
SQL = """CREATE TABLE `readings` (
  `id` INT NOT NULL,
  value DOUBLE
);
CREATE PROCEDURE `keep_value`(IN p_value DECIMAL(10,2), OUT p_count INT)
BEGIN
  DECLARE total, other INT DEFAULT 0;
  SELECT COUNT(*) INTO total FROM readings;
END;
CREATE VIEW latest AS SELECT * FROM readings;
"""
SHELL = """function Get-Value() {
    $total = 3
}
"""
SCRIPT = """const limit = 3;
function record(value, other) { let sum = `${value} x`; return (c) => c + sum; }
class Hub extends Base { constructor(x) { this.x = x; } run() {} }
"""
RUST = """pub struct Hub { size: u8 }
impl Hub {
    pub fn run(n: u8) -> u8 {
        let sum = n + 1;
        sum
    }
}
"""
CMAKE = "option(WITH_TESTS ON)\nset(SOURCES a.cpp)\nadd_library(hub STATIC a.cpp)\nfunction(show)\nendfunction()\n"

# file, text, and for each name its kind, line, and what it belongs to
EXPECTED = {
    ("box.cpp", CPP): """
        T: type parameter 1
        N: type parameter 1
        Box: class 2, function 6 Box
        operator: field 4 Box, function 5 Box
        m_size: field 10 Box
        m_other: field 10 Box
        kind: field 7 Box
        Small: value 7 Kind
        Large: value 7 Kind
        point: field 8 Box
        m_items: field 9 Box
        Item: alias 11 Box
        callback: field 12 Box
        Pair: class 14
        Pair2: class 14
        PairPtr: class 14
        Id: alias 15
        plain: function 16
        count: function 19 Hub, function 21 Hub
        value: parameter 19 count, parameter 21 count
        i: variable 23 count
        n: variable 23 count
        low: variable 24 count
        high: variable 24 count
        k: variable 25 count
        arg: variable 27 count
        lambda: variable 27 count
        problem: variable 28 count
        spot: variable 29 count
        LIMIT: macro 33
        kMax: variable 34
        first: field 14 Pair, function 35
        """,
    ("Reader.cs", SHARP): """
        Point: class 3
        X: field 3 Point
        Y: field 3 Point
        Size: class 4
        Width: field 4 Size
        Box: class 5
        label: parameter 5 Box
        Reader: class 7
        TItem: type parameter 7 Reader
        items: field 8 Reader
        Count: field 9 Reader
        Name: field 10 Reader
        Changed: field 11 Reader
        index: parameter 12 this
        ReadAsync: function 13 Reader
        TResult: type parameter 13 ReadAsync
        path: parameter 13 ReadAsync
        limit: parameter 13 ReadAsync
        line: variable 14 ReadAsync
        number: variable 15 ReadAsync
        Local: function 17 ReadAsync
        far: parameter 17 Local
        Other: function 18 ReadAsync
        near: parameter 18 Other
        stream: variable 19 ReadAsync
        text: variable 20 ReadAsync
        found: variable 21 ReadAsync
        file: variable 22 ReadAsync
        code: variable 23 ReadAsync
        message: variable 23 ReadAsync
        entry: variable 24 ReadAsync
        size: variable 24 ReadAsync
        Handler: function 27 Reader
        sender: parameter 27 Handler
        Mode: enum 28 Reader
        Off: value 28 Mode
        On: value 28 Mode
        """,
    ("hub.py", PYTHON): """
        place: module 1
        sep: module 1
        np: module 2
        json: module 2
        LIMIT: variable 3
        Hub: class 4
        size: field 6 Hub
        record: function 7 Hub
        value: parameter 7 record
        rest: parameter 7 record
        scale: parameter 7 record
        more: parameter 7 record
        total: variable 9 record
        count: variable 9 record
        index: variable 10 record
        item: variable 10 record
        file: variable 11 record
        second: variable 11 record
        problem: variable 13 record
        found: variable 14 record
        entry: variable 16 record
        later: function 17 Hub
        outer: function 18
        a: parameter 18 outer
        b: parameter 19 outer
        """,
    ("tool.au3", AUTOIT): """
        $LIMIT: variable 2
        $NAME: variable 2
        Record: function 3
        $value: parameter 3 Record
        $list: parameter 3 Record
        $scale: parameter 3 Record
        $sum: variable 4
        $i: variable 5
        """,
    ("schema.sql", SQL): """
        readings: class 1
        id: field 2 readings
        value: field 3 readings
        keep_value: function 5
        p_value: parameter 5 keep_value
        p_count: parameter 5 keep_value
        total: variable 7
        other: variable 7
        latest: class 10
        """,
    ("tool.ps1", SHELL): "$total: variable 2",
    ("hub.js", SCRIPT): """
        limit: variable 1
        record: function 2
        value: parameter 2 record
        sum: variable 2 record
        Hub: class 3
        run: function 3 Hub
        """,
    ("hub.rs", RUST): """
        Hub: class 1, class 2
        run: function 3 Hub
        sum: variable 4 run
        """,
    ("CMakeLists.txt", CMAKE): """
        WITH_TESTS: variable 1
        SOURCES: variable 2
        hub: variable 3
        show: function 4
        """,
}


@pytest.mark.parametrize(("path", "text"), EXPECTED, ids=[path for path, _ in EXPECTED])
def test_every_name_is_found_where_it_is_declared(path, text):
    file, wrong = CodeFile(path, text), []
    for row in EXPECTED[path, text].strip().splitlines():
        name, _, wanted = row.strip().partition(": ")
        found = ", ".join(
            f"{d.kind} {d.line} {d.container}".strip()
            for d in file.declarations(name)
            if not d.weak or d.kind == "module"
        )
        if found != wanted:
            wrong.append(f"{name}: {found or 'nothing'} instead of {wanted}")
    assert not wrong, "\n".join(wrong)


@pytest.mark.parametrize(
    ("path", "text", "name", "signature"),
    [
        ("Reader.cs", SHARP, "line", "foreach (var line in await File.ReadAllLinesAsync(path))"),
        ("Reader.cs", SHARP, "number", "out var number"),
        ("Reader.cs", SHARP, "found", "is { Count: > 2 } found"),
        ("Reader.cs", SHARP, "Point", "public record Point(int X, int Y)"),
        ("box.cpp", CPP, "n", "int n = value"),
        ("box.cpp", CPP, "low", "auto [low, high] = pair"),
        ("schema.sql", SQL, "p_value", "p_value DECIMAL(10,2)"),
    ],
)
def test_what_is_shown_of_a_declaration(path, text, name, signature):
    assert CodeFile(path, text).declarations(name)[0].signature == signature


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("class A { void F() { G(out total); } }", "total"),
        ("class A { void F() { if (a is null) return; } }", "a"),
        ("class A { void F() { Call(first, second); } }", "second"),
        ("class A { void F<T>() where T : B { } }", "B"),
        ("class A { int x = Map<int, string>(y); }", "y"),
        ("class A { void F() { foreach (var i in list) { } } }", "list"),
        ("class A { void F() { this[index] = 3; } }", "index"),
    ],
)
def test_a_use_in_csharp_is_no_declaration(text, name):
    assert CodeFile("a.cs", text).declarations(name) == []


def test_a_constraint_does_not_hide_the_body():
    """`class {` at the end of a header is no type without a name."""
    text = "class A {\n  void F<T>(T a) where T : class {\n    int b = 1;\n  }\n}\n"
    file = CodeFile("a.cs", text)
    scope = next(s for s in file.scopes if s.short == "F")
    assert (file.line_of(scope.body), file.line_of(scope.end)) == (2, 4)
    assert file.declarations("b")[0].container == "F"


@pytest.mark.parametrize(
    ("name", "path", "answer"),
    [
        ("return", "a.cpp", True),
        ("record", "a.cpp", False),
        ("FUNC", "a.au3", True),
        ("elif", "a.py", True),
        ("hub", "a.sql", False),
    ],
)
def test_words_of_a_language(name, path, answer):
    assert is_keyword(name, path) is answer


def test_files_of_unknown_languages_declare_nothing():
    assert CodeFile("a.xyz", "int value = 3;").declarations("value") == []
