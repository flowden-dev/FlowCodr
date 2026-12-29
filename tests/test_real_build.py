"""Builds with the Visual Studio of this computer. Skipped where none is installed."""

import sys

import pytest
from conftest import run
from cpp_project import project_text, solution_text

from flowcodr import guard, toolchain
from flowcodr.builder import Builder
from flowcodr.buildmodel import Options, Order, Setup
from flowcodr.buildsetup import look_at
from flowcodr.catalog import SETTINGS
from flowcodr.engine import FileState
from flowcodr.solution import Mode
from flowcodr.vcxproj import ProjectFile

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")

MAIN = "app/main.cpp"
GOOD = b'#include <cstdio>\n\nint main() {\n    std::puts("built");\n    return 0;\n}\n'


@pytest.fixture(scope="module")
def studio():
    found = [s for s in toolchain.installed() if s.newest_toolset]
    if not found:
        pytest.skip("needs Visual Studio with C++")
    return found[0]


@pytest.fixture
def program(repo, studio):
    (repo / "app").mkdir()
    (repo / "app.sln").write_bytes(solution_text(("app",)).encode())
    project = project_text("app", ["main.cpp"], studio.newest_toolset)
    (repo / "app/app.vcxproj").write_bytes(project.encode())
    (repo / MAIN).write_bytes(GOOD)
    (repo / ".gitignore").write_text("build/\nx64/\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "program")
    return repo


def built(engine, repo, tmp_path, *patched, test=False, options=None):
    setup = Setup("app.sln", ("Release|x64",))
    order = Order(
        repo,
        repo / "app.sln",
        setup.modes,
        setup,
        options or Options(),
        test=test,
        patched=patched,
        copies=tmp_path / "copies",
        logs=tmp_path / "logs",
    )
    return Builder(order, engine.git).run()


def test_a_program_is_built(engine, program, tmp_path):
    report = built(engine, program, tmp_path)
    assert report.ok, "\n".join(report.lines)
    assert report.compiled == 1 and report.peak > 0
    assert report.outputs[-1].endswith("app.exe") and (program / "build/Release/app.exe").is_file()


def test_everything_about_a_solution_can_be_read(program):
    facts = look_at(program, Setup("app.sln", ("Release|x64",)), Options())
    assert facts.problem == "" and facts.solution is not None and facts.studio is not None


def test_changed_settings_are_what_msbuild_reads(engine, program, tmp_path):
    place, release = program / "app/app.vcxproj", Mode("Release", "x64")
    file = ProjectFile.read(place)
    for key, value in (
        ("/TargetName", "renamed"),
        ("ClCompile/LanguageStandard", "stdcpp17"),
        ("ClCompile/PreprocessorDefinitions", "RIGHT;%(PreprocessorDefinitions)"),
        ("Link/StackReserveSize", "4194304"),
        ("Configuration/CharacterSet", "Unicode"),
    ):
        file = file.changed(SETTINGS[key], release, value)
    place.write_bytes(file.data)
    (program / MAIN).write_bytes(
        b"#if !defined(RIGHT) || !defined(UNICODE)\n#error no\n#endif\n" + GOOD
    )
    report = built(engine, program, tmp_path)
    assert report.ok, "\n".join(report.lines)
    assert (program / "build/Release/renamed.exe").is_file()


def test_errors_of_a_test_build_lead_to_the_repository(engine, program, tmp_path):
    bad = FileState(MAIN, GOOD.replace(b"return 0;", b"return missing;"))
    report = built(engine, program, tmp_path, bad, test=True)
    assert not report.ok
    problem = next(p for p in report.problems if p.code == "C2065")
    assert problem.line == 5 and problem.path.casefold() == str(program / "app/main.cpp").casefold()
    assert not (program / "build").exists()
    # the copy is up to date again, so the same project builds
    assert built(engine, program, tmp_path, test=True).ok


def test_the_guard_stops_a_compiler(engine, program, tmp_path, monkeypatch):
    """A table that needs far more memory than the limit."""
    table = b"""#include <array>
struct Entry { int a = 1, b = 2, c = 3, d = 4; bool e = false; float f = 1.0f; };
struct Slot { std::array<Entry, 64> entries{}; int used = 0; };
inline std::array<Slot, 4096> g_slots{};
int main() { return g_slots[0].used; }
"""
    allowed = guard.Allowance(900 * guard.MB, 1, 256 * guard.MB)
    monkeypatch.setattr("flowcodr.builder.guard.allowance", lambda *a, **k: allowed)
    monkeypatch.setattr("flowcodr.builder.guard.is_enough", lambda allowed: True)
    report = built(engine, program, tmp_path, FileState(MAIN, table), test=True)
    if report.ok:
        pytest.skip("this compiler needs less memory for the table")
    assert report.stopped == "memory", "\n".join(report.lines)
    assert report.peak < 2 * guard.GB
    first = report.problems[0]
    assert first.source == "Build guard" and first.name == "main.cpp"
    assert any("Table with" in p.text for p in report.problems)


def test_the_system_enforces_the_limit(tmp_path):
    """Windows itself refuses the memory, even if nobody looks in time."""
    code = "try:\n    data = bytearray(700 * 1024 * 1024)\nexcept MemoryError:\n    raise SystemExit(7)\n"
    container = guard.Container(300 * guard.MB)
    try:
        process = container.start([sys.executable, "-c", code], tmp_path, None)
        process.communicate(timeout=60)
        assert process.returncode == 7
    finally:
        container.kill()
        container.close()
