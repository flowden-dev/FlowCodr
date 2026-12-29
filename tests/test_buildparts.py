"""The output of MSBuild, the guard for the memory, tables that fill it, and messages."""

import subprocess
import sys
import time

import pytest

from flowcodr import guard, hazards
from flowcodr.builder import Report
from flowcodr.buildlog import Problem, Reader, causes
from flowcodr.feedback import Subject, build_message

GB = guard.GB


def understood(text: str, **options) -> Reader:
    reader = Reader(**options)
    for line in text.strip("\n").split("\n"):
        reader.feed(line)
    return reader


# output


def test_errors_with_their_notes():
    reader = understood(
        r"""
  main.cpp
  2>C:\work\app\Session.cpp(42,13): error C2664: 'void f(int)': cannot convert argument [C:\work\app\app.vcxproj]
  2>      C:\work\app\Session.hpp(7,6):
  2>      see declaration of 'f'
C:\work\app\Session.cpp(42,13): error C2664: 'void f(int)': cannot convert argument [C:\work\app\app.vcxproj]
Session.obj : error LNK2019: unresolved external symbol "int __cdecl Count(void)" referenced in function main [C:\work\app\app.vcxproj]
C:\work\bin\app.exe : fatal error LNK1120: 1 unresolved externals [C:\work\app\app.vcxproj]
"""
    )
    first, second, third = reader.problems
    assert (first.path, first.line, first.column) == (r"C:\work\app\Session.cpp", 42, 13)
    assert first.code == "C2664" and first.project.endswith("app.vcxproj")
    assert len(first.details) == 2 and "see declaration" in first.details[1]
    assert (second.name, second.code) == ("Session.obj", "LNK2019")
    assert causes(reader.problems) == [first, second] and third.code == "LNK1120"
    assert reader.compiled == 1 and reader.file == "main.cpp"


@pytest.mark.parametrize(
    "line",
    [
        "    0 Error(s)",
        "    0 Warning(s)",
        "  error handling is on",
        "  Checking for errors: none",
        "Build succeeded.",
        "  app.vcxproj -> C:\\work\\bin\\app.exe",
    ],
)
def test_lines_that_are_no_problems(line):
    assert understood(line).problems == []


def test_programs_without_a_file_and_other_languages():
    reader = understood(
        r"""
cl : Command line warning D9025: overriding '/W3' with '/W4' [C:\w\app.vcxproj]
MSBUILD : error MSB1009: Project file does not exist.
C:\w\a.cpp(3): Fehler C2143: Syntaxfehler: Es fehlt ";" vor "}" [C:\w\app.vcxproj]
"""
    )
    assert [(p.kind, p.code, p.name) for p in reader.problems] == [
        ("warning", "D9025", "cl"),
        ("error", "MSB1009", "MSBUILD"),
        ("error", "C2143", "a.cpp"),
    ]


def test_results_and_phases():
    reader = understood("  Generating code\n  app.vcxproj -> C:\\work\\bin\\app.exe\n")
    assert reader.outputs == ["C:\\work\\bin\\app.exe"]
    reader.feed("  VMProtect Ultimate v 3.9 build 1")
    assert reader.phase == "Protecting"
    reader.feed("cl : fatal error C1060: compiler is out of heap space")
    assert reader.ran_out_of_memory()


# memory


def test_the_limit_leaves_room_for_everything_else():
    memory = guard.Memory(32 * GB, 28 * GB, 40 * GB)
    allowed = guard.allowance(memory, 70, 0, 16)
    assert allowed.memory == 32 * GB * 70 // 100 and 1 < allowed.jobs <= 15
    # what other programs use already is not counted on
    tight = guard.allowance(guard.Memory(32 * GB, 6 * GB, 40 * GB), 70, 0, 16)
    assert tight.memory < 6 * GB and tight.jobs <= 3
    assert not guard.is_enough(guard.allowance(guard.Memory(8 * GB, GB, 8 * GB)))
    idle = guard.Memory(32 * GB, 32 * GB, 40 * GB)
    assert guard.allowance(idle, 500, 3, 16).memory == 32 * GB * 90 // 100
    assert guard.allowance(memory, 70, 3, 16).jobs == 3


def test_the_container_ends_programs_that_were_started_inside(tmp_path):
    marker = tmp_path / "alive"
    child = f"import time,pathlib\nwhile True:\n pathlib.Path({str(marker)!r}).write_text(str(time.time())); time.sleep(.05)"
    parent = f"import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-c',{child!r}])\ntime.sleep(60)"
    container = guard.Container(GB)
    process = container.start([sys.executable, "-c", parent], tmp_path, None)
    deadline = time.monotonic() + 20
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert marker.exists() and container.usage() > 0
    container.kill()
    process.wait(10)
    container.close()
    time.sleep(0.3)
    seen = marker.read_text()
    time.sleep(0.3)
    assert marker.read_text() == seen
    assert isinstance(process, subprocess.Popen)


# tables


ENTRY = "struct Entry { int id = 0; int kind = 1; int score = 2; int extra = 3; };\n"


def tables(text: str, **more) -> list[tuple[str, int, int]]:
    files = {"a.hpp": text, **{name: body for name, body in more.items()}}
    return [(h.path, h.line, h.count) for h in hazards.find_all(files)]


@pytest.mark.parametrize(
    ("line", "count"),
    [
        ("inline std::array<Entry, 40000> kTable{};", 160_000),
        ("std::array<std::array<Entry, 400>, 100> g_table = {};", 160_000),
        ("static Entry s_table[200][200] = {};", 160_000),
        ("Entry g_table[100000];", 400_000),
        ("std::array<Entry, 1 << 16> g_table;", 262_144),
        # few of them, or nothing to work out
        ("inline std::array<Entry, 100> kTable{};", 0),
        ("std::array<int, 4000000> g_numbers{};", 0),
        ("char g_buffer[1 << 24];", 0),
        ("Entry* g_table[100000] = {};", 0),
        ("std::vector<Entry> g_table(100000);", 0),
        ("// std::array<Entry, 100000> kTable{};", 0),
    ],
)
def test_tables_that_the_compiler_fills(line, count):
    found = tables(f"{ENTRY}{line}\n")
    assert found == ([("a.hpp", 2, count)] if count else [])


def test_sizes_come_from_other_files(tmp_path):
    (tmp_path / "limits.hpp").write_text("inline constexpr size_t kMost = 8192;\n")
    text = f'#include "limits.hpp"\n{ENTRY}std::array<Entry, kMost * 4> g_table{{}};\n'
    (found,) = hazards.in_patch(tmp_path, {}, {"a.hpp": text})
    assert (found.line, found.count) == (3, 8192 * 4 * 4)
    # a table that was there before is not the fault of the patch
    assert hazards.in_patch(tmp_path, {"a.hpp": text}, {"a.hpp": text + "int more;\n"}) == []


# messages


@pytest.fixture
def report(repo):
    return Report(
        str(repo),
        "app.sln",
        ["Release|x64"],
        failed_mode="Release x64",
        studio="Visual Studio 2022 (17.14)",
        problems=[
            Problem("error", "The command exited with code 2.", "MSB6006"),
            Problem("error", "'x': undeclared", "C2065", str(repo / "hello.cpp"), 2, 5),
            Problem("error", "in a header", "C1", r"C:\Windows Kits\windows.h", 9),
            Problem("warning", "unused", "C4100", str(repo / "hello.cpp"), 1),
        ],
    )


def test_a_failed_build_without_a_patch(engine, repo, report):
    text, count = build_message(engine, repo, report)
    assert text.startswith("The build of my project fails.")
    errors = text.split("## Errors")[1].split("```")[1]
    # the cause goes first, warnings stay out
    assert errors.index("C2065") < errors.index("MSB6006") and "C4100" not in errors
    assert "hello.cpp(2,5): error C2065: 'x': undeclared" in errors
    assert str(repo) not in text and count == 1
    assert "> 2      return 1;" in text and text.rstrip().endswith("Send me a patch.")


def test_a_message_about_the_memory(engine, repo, report, patch):
    report.stopped, report.limit, report.slowed = "memory", 20 * GB, True
    report.problems = [
        Problem("error", "The compiler needs more than 20 GB", path=str(repo / "hello.cpp")),
        Problem("warning", "Table with 860,160 values", path=str(repo / "hello.cpp"), line=2),
    ]
    subject = Subject("hello.patch", repo.name, stage="applied")
    text, _ = build_message(engine, repo, report, subject, patch)
    assert "now the build fills the memory of my computer" in text
    assert "more than 20.0 GB" in text and "one file at a time" in text
    assert "Table with 860,160 values" in text
    assert "send me a new patch that builds on it" in text


def test_a_message_without_errors_has_the_end_of_the_output(engine, repo, report):
    report.problems, report.lines = [], [f"line {i}" for i in range(100)]
    text, count = build_message(engine, repo, report)
    assert "line 99" in text and "line 10\n" not in text and count == 0
