"""Solutions for .NET: what they offer, how the SDK is called, and what its output means. The
builds at the end need a real SDK and are skipped without one."""

import os
import sys
from dataclasses import replace
from pathlib import Path

import dotnet_project
import pytest

from flowcodr import builder, dotnet, guard, toolchain
from flowcodr.builder import builder_for, can_build, open_solution, program_in, proposed
from flowcodr.buildmodel import Order, Setup
from flowcodr.dotnet import DotnetReader, Sdk
from flowcodr.git import Git
from flowcodr.solution import Mode
from flowcodr.testcopy import leads_outside

SDK = Sdk(Path("C:/Program Files/dotnet/dotnet.exe"), ("10.0.100",))
TESTS, FORMAT, PUBLISH = "Tests|@Debug", "Format|@", "Publish|@Release"
needs_sdk = pytest.mark.skipif(dotnet_project.sdk() is None, reason="needs the .NET SDK")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "hub"
    root.mkdir()
    dotnet_project.fill(root)
    dotnet_project.commit(root)
    return root


# without an SDK


def test_the_newest_sdk_is_named(tmp_path, monkeypatch):
    name = "dotnet.exe" if sys.platform == "win32" else "dotnet"
    monkeypatch.setenv("DOTNET_ROOT", str(tmp_path))
    monkeypatch.setattr(dotnet.shutil, "which", lambda _: None)
    for variable in ("ProgramW6432", "ProgramFiles"):
        monkeypatch.delenv(variable, raising=False)
    assert dotnet.find() is None
    (tmp_path / name).write_bytes(b"")
    assert dotnet.find() is None, "it only runs programs"
    for version in ("9.0.300", "10.0.100-rc.1", "10.0.100", "8.0.400"):
        (tmp_path / "sdk" / version).mkdir(parents=True)
        (tmp_path / "sdk" / version / "dotnet.dll").write_bytes(b"")
    (tmp_path / "sdk/broken").mkdir()
    found = dotnet.find()
    assert found.name == ".NET SDK 10.0.100" and len(found.versions) == 4


def test_a_solution_offers_its_steps(repo):
    solution = open_solution(repo / "Hub.sln")
    assert [str(mode) for mode in solution.modes] == [
        "Debug",
        "Release",
        "Tests Debug",
        "Tests Release",
        "Format",
        "Publish Release",
    ]
    assert dotnet.is_modern(solution) and solution.managed and not solution.native
    setup = proposed(repo)
    assert setup.modes == ("Release|Any CPU",) and setup.test_modes == (TESTS,)
    assert setup.later_modes == setup.modes and setup.kind == "sharp"


def test_without_tests_a_patch_is_only_built(tmp_path):
    dotnet_project.fill(tmp_path, tests=False)
    setup = proposed(tmp_path)
    assert setup.test_modes == ("Release|Any CPU",)
    names = [str(mode) for mode in open_solution(tmp_path / "Hub.sln").modes]
    assert not any("Tests" in name for name in names)


def test_a_repository_with_only_a_project(tmp_path):
    (tmp_path / "Tool.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        "<TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>"
    )
    setup = proposed(tmp_path)
    assert setup.solution == "Tool.csproj" and setup.kind == "sharp"
    assert str(Mode.parse(setup.modes[0])) == "Release"


def test_the_commands_for_each_step(repo, tmp_path):
    solution, place = open_solution(repo / "Hub.sln"), str(repo / "Hub.sln")
    mode = solution.find_mode("Release|Any CPU")
    command = dotnet.build_command(SDK, solution, mode, "Rebuild", 3, tmp_path / "log.txt")
    assert command[1:5] == ["build", place, "-c", "Release"]
    assert "-m:3" in command and not any("Platform" in part for part in command)
    wide = Mode("Release", "x64")
    assert "-p:Platform=x64" in dotnet.build_command(SDK, solution, wide, "Build", 1, None)
    assert "--no-incremental" in command and "-nr:false" in command
    assert dotnet.build_command(SDK, solution, mode, "Clean", 1, None)[1] == "clean"

    def step(key):
        chosen = solution.find_mode(key)
        return dotnet.step_command(SDK, solution, chosen, tmp_path, 2, ["--filter", "Name~A"])

    tests = step(TESTS)
    assert tests[1:5] == ["test", place, "-c", "Debug"] and tests[-2:] == ["--filter", "Name~A"]
    assert str(tmp_path) in tests and "trx" in tests
    assert step(FORMAT)[1:4] == ["format", place, "--verify-no-changes"]
    assert step(PUBLISH)[1:3] == ["publish", str(repo / "App/App.csproj")], "only the program"


def test_the_newer_runner_has_another_command(repo, tmp_path):
    solution = open_solution(repo / "Hub.sln")
    (repo / "global.json").write_text(
        '{\n  // chosen by the team\n  "test": {"runner": "Microsoft.Testing.Platform"}\n}'
    )
    assert dotnet.own_runner(repo / "App")
    command = dotnet.step_command(SDK, solution, solution.find_mode(TESTS), tmp_path, 1, [])
    assert command[1:4] == ["test", "--solution", str(repo / "Hub.sln")]
    for text in ("{", "[]", '{"test": 3}', "{}"):
        (repo / "global.json").write_text(text)
        assert not dotnet.own_runner(repo)


@pytest.mark.parametrize(
    "given, kept",
    [
        (["-p:A=1", "--filter", "Name~A", "-v:n"], ["-p:A=1", "-v:n"]),
        (["--filter=A", "--blame", "-p:B=2"], ["-p:B=2"]),
        (["-p:A=1", "--", "RunConfiguration.X=1"], ["-p:A=1"]),
        ([], []),
    ],
)
def test_options_of_the_tests_never_reach_a_build(given, kept):
    assert dotnet.for_builds(given) == kept


TRX = """<?xml version="1.0" encoding="utf-8"?>
<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">
  <Results>
    <UnitTestResult testName="Hub.LimitTests.Good" outcome="Passed" />
    <UnitTestResult testName="Hub.LimitTests.Bad(value: 3.5)" outcome="Failed">
      <Output><ErrorInfo>
        <Message>Assert.Equal() Failure
Expected: 1
Actual:   2</Message>
        <StackTrace>   {trace}</StackTrace>
      </ErrorInfo></Output>
    </UnitTestResult>
    <UnitTestResult testName="Slow" outcome="Timeout" />
  </Results>
  <ResultSummary outcome="Failed"><RunInfos>
    <RunInfo outcome="Error"><Text>Test host process crashed
Stack overflow.</Text></RunInfo>
    <RunInfo outcome="Warning"><Text>Only a remark</Text></RunInfo>
  </RunInfos></ResultSummary>
</TestRun>
"""


@pytest.mark.parametrize(
    "trace",
    [
        "at Hub.LimitTests.Bad(Double value) in C:\\code\\hub\\Tests\\LimitTests.cs:line 14",
        "bei Hub.LimitTests.Bad(Double value) in C:\\code\\hub\\Tests\\LimitTests.cs:Zeile 14.",
        "at Xunit.Assert.Equal() in /_/src/Assert.cs:line 9\n   at Hub.LimitTests.Bad() in "
        "C:\\code\\hub\\Tests\\LimitTests.cs:line 14",
    ],
)
def test_failed_tests_with_their_place(tmp_path, trace):
    (tmp_path / "deep").mkdir()
    (tmp_path / "deep/a.trx").write_text(TRX.replace("{trace}", trace), encoding="utf-8")
    (tmp_path / "broken.trx").write_text("<TestRun")
    bad, slow, run = dotnet.failures(tmp_path)
    assert bad.path == "C:\\code\\hub\\Tests\\LimitTests.cs" and bad.line == 14
    assert bad.text == "Bad: Assert.Equal() Failure" and bad.details[:2] == (
        "Expected: 1",
        "Actual:   2",
    )
    assert slow.text == "Slow: failed" and not slow.path
    assert run.text == "Test host process crashed" and run.details == ("Stack overflow.",)
    assert dotnet.failures(tmp_path / "nothing") == []


def test_the_output_is_understood():
    reader = DotnetReader()
    for line in (
        "  Lib -> C:\\code\\hub\\Lib\\bin\\Debug\\net10.0\\Lib.dll",
        "C:\\code\\hub\\App\\Program.cs(3,5): error CS0103: The name 'x' does not exist "
        "[C:\\code\\hub\\App\\App.csproj::TargetFramework=net10.0]",
        "C:\\code\\hub\\App\\Program.cs(4,1): error WHITESPACE: Fix whitespace formatting. "
        "[C:\\code\\hub\\App\\App.csproj]",
        "C:\\code\\hub\\App\\App.csproj : error NU1101: Unable to find package Nothing.",
    ):
        reader.feed(line)
    assert reader.outputs == ["C:\\code\\hub\\Lib\\bin\\Debug\\net10.0\\Lib.dll"]
    assert [p.code for p in reader.problems] == ["CS0103", "WHITESPACE", "NU1101"]
    assert reader.problems[0].project == "C:\\code\\hub\\App\\App.csproj"


def test_the_newer_runner_tells_what_failed():
    reader = DotnetReader()
    reader.mode = Mode.parse(TESTS)
    for line in (
        "Running tests from bin/Debug/net10.0/Tests.dll (net10.0|x64)",
        "failed Hub.LimitTests.Bad (21ms)",
        "  Assert.Equal() Failure",
        "  Actual: 2",
        "    at Hub.LimitTests.Bad() in C:\\code\\hub\\Tests\\LimitTests.cs:14",
        "Test run summary: Failed!",
        "  total: 9",
    ):
        reader.feed(line)
    (bad,) = dotnet.told_failures(reader)
    assert bad.line == 14 and bad.text == "Bad: Assert.Equal() Failure"
    assert bad.details == (
        "Actual: 2",
        "at Hub.LimitTests.Bad() in C:\\code\\hub\\Tests\\LimitTests.cs:14",
    )


def test_the_program_lies_beside_its_library(tmp_path):
    for name in ("Lib.dll", "App.dll", "App.exe"):
        (tmp_path / name).write_bytes(b"")
    outputs = [str(tmp_path / name) for name in ("App.dll", "Lib.dll")]
    assert program_in(outputs) == tmp_path / "App.exe"
    assert program_in([str(tmp_path / "Lib.dll")]) is None and program_in([]) is None


def test_projects_that_leave_the_repository(repo):
    solution = open_solution(repo / "Hub.sln")
    assert leads_outside(repo, solution) == ""
    path = repo / "App/App.csproj"
    path.write_text(path.read_text().replace("..\\Lib\\Lib.csproj", "..\\..\\other\\Lib.csproj"))
    os.utime(path, ns=(1, 1))
    assert leads_outside(repo, solution) == "..\\..\\other\\Lib.csproj"


def test_what_this_computer_can_build(repo, monkeypatch):
    setup = proposed(repo)
    monkeypatch.setattr(builder, "installed", lambda: ())
    monkeypatch.setattr(dotnet, "find", lambda: None)
    assert not can_build(repo, setup)
    monkeypatch.setattr(dotnet, "find", lambda: SDK)
    assert can_build(repo, setup)
    (repo / "Hub.sln").unlink()
    assert not can_build(repo, setup) and not can_build(repo, Setup())


OLDER = """<?xml version="1.0" encoding="utf-8"?>
<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup><OutputType>Library</OutputType></PropertyGroup>
  <PropertyGroup Condition="'$(Configuration)|$(Platform)' == 'Debug|AnyCPU'" />
  <PropertyGroup Condition="'$(Configuration)|$(Platform)' == 'Release|AnyCPU'" />
  <ItemGroup><Reference Include="nunit.framework" /></ItemGroup>
</Project>
"""


def test_projects_of_the_framework_need_visual_studio(tmp_path, monkeypatch):
    """They are built by MSBuild, which also gets their packages, and tested by VSTest."""
    root = tmp_path / "old"
    root.mkdir()
    (root / "Old.Tests.csproj").write_text(OLDER)
    dotnet_project.commit(root)
    folder = tmp_path / "studio"
    runner = folder / "Common7/IDE/CommonExtensions/Microsoft/TestWindow/vstest.console.exe"
    runner.parent.mkdir(parents=True)
    runner.write_bytes(b"")
    studio = toolchain.Studio("Visual Studio", "17.14", folder, folder / "MSBuild.exe", frozenset())
    monkeypatch.setattr(builder, "installed", lambda: (studio,))
    output = root / "bin/Debug/Old.Tests.dll"
    started, start = [], guard.Container.start

    def stand_in(container, command, cwd, env):
        started.append(command)
        if Path(command[0]).name == "MSBuild.exe":
            text = f"  Old.Tests -> {output}"
        else:
            results = Path(command[-1].partition(":")[2])
            (results / "r.trx").write_text(TRX.replace("{trace}", ""))
            text = "  Failed Bad"
        return start(container, [sys.executable, "-c", f"print({text!r})"], cwd, env)

    monkeypatch.setattr(guard.Container, "start", stand_in)
    solution = open_solution(root / "Old.Tests.csproj")
    assert not dotnet.is_modern(solution)
    assert [str(m) for m in solution.modes] == ["Debug", "Release", "Tests Debug", "Tests Release"]
    setup = proposed(root)
    order = Order(root, solution.path, setup.test_modes, setup, logs=tmp_path / "logs")
    report = builder_for(order, Git(), lambda *_: None, lambda *_: None).run()
    build, tests = started
    assert "-restore" in build and "-p:RestorePackagesConfig=true" in build
    assert tests[:2] == [str(runner), str(output)]
    assert not report.ok and [p.text for p in report.problems][:1] == [
        "Bad: Assert.Equal() Failure"
    ]
    assert report.summary == "Tests Debug failed: 3 errors"


# with the real SDK


@pytest.fixture
def go(repo, tmp_path):
    def start(*modes, **more):
        setup = more.pop("setup", None) or proposed(repo)
        folders = {"copies": tmp_path / "copies", "logs": tmp_path / "logs"}
        order = Order(repo, repo / setup.solution, modes, setup, **folders, **more)
        return builder_for(order, Git(), lambda *_: None, lambda *_: None).run()

    return start


def edit(path: Path, old: str, new: str):
    text = path.read_text()
    assert text.count(old) == 1
    path.write_text(text.replace(old, new))


@needs_sdk
def test_build_and_clean(repo, go):
    report = go("Release|Any CPU")
    assert report.ok and report.summary == "Build succeeded", report.lines
    assert report.studio.startswith(".NET SDK")
    program = program_in(report.outputs)
    assert program is not None and program.stem == "App", "the program goes before its libraries"
    assert go("Release|Any CPU", action="Clean").ok and not program.exists()


@needs_sdk
def test_an_error_names_its_line(repo, go):
    edit(repo / "Lib/Limits.cs", "value < 0", "valu < 0")
    report = go("Release|Any CPU")
    (problem,) = report.problems
    assert (problem.code, problem.line) == ("CS0103", 7) and Path(problem.path).name == "Limits.cs"
    assert report.summary == "Build failed: 1 error"


@needs_sdk
def test_tests_in_a_copy_leave_the_repository_alone(repo, go):
    before = sorted(path.relative_to(repo) for path in repo.rglob("*") if ".git" not in path.parts)
    edit(repo / "Tests/LimitTests.cs", "Limits.Check(-2)", "Limits.Check(-2) + 1")
    report = go(TESTS, test=True)
    (problem,) = report.problems
    assert problem.text == "NeverNegative: Expected 0, was 1" and problem.line == 14
    assert Path(problem.path) == repo / "Tests/LimitTests.cs", "the real file, not the copy"
    after = sorted(path.relative_to(repo) for path in repo.rglob("*") if ".git" not in path.parts)
    assert after == before


@needs_sdk
def test_format_and_publish(repo, go):
    assert go(FORMAT).ok
    report = go(PUBLISH)
    assert report.ok and report.summary == "Publish Release passed"
    edit(repo / "Lib/Limits.cs", "        return value", "      return value")
    report = go(FORMAT)
    assert [p.code for p in report.problems] == ["WHITESPACE"] and not report.ok


@needs_sdk
def test_one_field_has_the_options_for_builds_and_tests(repo, go):
    options = "-p:DefineConstants=STRICT --filter FullyQualifiedName~Keeps"
    edit(
        repo / "Lib/Limits.cs", "namespace Hub;", "#if !STRICT\n#error off\n#endif\nnamespace Hub;"
    )
    setup = replace(proposed(repo), arguments=options)
    assert go("Release|Any CPU", setup=setup).ok and go(TESTS, setup=setup).ok
    assert not go("Release|Any CPU").ok


@needs_sdk
def test_new_warnings_of_a_patch(repo, go, tmp_path):
    from flowcodr.patch import Patch

    edit(repo / "Lib/Limits.cs", "        return value", "        int old;\n        return value")
    report = go("Release|Any CPU")
    assert report.ok and report.warnings == 1 and not report.fresh
    dotnet_project.commit(repo)
    edit(repo / "Lib/Limits.cs", "        int old;\n", "        int old;\n        int more;\n")
    raw = dotnet_project.git(repo, "diff")
    report = go("Release|Any CPU", cause=Patch.parse(raw, "more.patch"))
    assert report.ok and report.warnings == 2 and report.fresh == 1
    assert [p.text for p in report.problems if p.fresh] == [
        "The variable 'more' is declared but never used"
    ]
    assert report.summary == "Build succeeded, 2 warnings, 1 new"
