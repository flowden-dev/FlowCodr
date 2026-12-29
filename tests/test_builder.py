import json
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import run
from cpp_project import fill, install_studio, project_text

from flowcodr import builder, cancel, guard
from flowcodr.builder import Builder, proposed, reports
from flowcodr.buildmodel import LATER, TEST, Options, Order, Report, Setup
from flowcodr.buildsetup import look_at
from flowcodr.engine import FileState
from flowcodr.git import Git
from flowcodr.solution import Mode, find, read
from flowcodr.testcopy import folder_for


def order(repo, tmp_path, **changes) -> Order:
    setup = changes.setdefault("setup", Setup("app.sln", ("Release|x64",)))
    usual = Order(
        repo,
        repo / "app.sln",
        setup.modes,
        setup,
        copies=tmp_path / "copies",
        logs=tmp_path / "logs",
    )
    return replace(usual, **changes)


def build(what: Order, **parts) -> Report:
    return Builder(what, Git(), **parts).run()


def test_the_proposal_is_the_release_build(cpp_repo):
    setup = proposed(cpp_repo)
    assert setup.solution == "app.sln"
    # the projects say most about this one
    assert setup.modes == ("Release|x64",)
    assert setup.ready


def test_a_repository_without_a_solution_has_no_proposal(repo):
    assert not proposed(repo).ready


def test_the_release_build_is_proposed(cpp_repo):
    file = cpp_repo / ".vs/app/v17/.suo"
    file.parent.mkdir(parents=True)
    file.write_bytes(
        b"\xd0\xcf" * 50 + "ActiveCfg\0\0 = Shipping|x64;".encode("utf-16-le") + b"\1\0"
    )
    # the release build stays the first choice, for the platform that was open
    assert proposed(cpp_repo).modes == ("Release|x64",)
    file.write_bytes("ActiveCfg\0\0 = Debug|x86;".encode("utf-16-le"))
    assert proposed(cpp_repo).modes == ("Release|x86",)


def test_setup_survives_wrong_values():
    setup = Setup.load({"solution": 5, "modes": ["Release|x64"], "test": 7, "new": 1})
    assert setup == Setup(modes=("Release|x64",))
    assert Setup.load(json.loads(json.dumps(setup.dump()))) == setup
    assert Setup.load(None) == Setup()
    # what version 2.0.0 saved
    old = Setup.load({"solution": "a.sln", "test_first": False, "build_after": True})
    assert (old.test, old.later) == ("off", "")
    old = Setup.load({"solution": "a.sln", "modes": ["Release|x64"], "test_first": True})
    assert old.test_modes == old.later_modes == ("Release|x64",)
    assert Setup.load(old.dump()) == old


def test_steps_take_over_what_is_not_chosen():
    setup = Setup("a.sln", ("Release|x64",), test_modes=("Debug|x64",), quick_later="off")
    assert setup.wanted() == setup.wanted(LATER) == ("Release|x64",)
    assert setup.wanted(TEST) == setup.wanted(TEST, quick=True) == ("Debug|x64",)
    assert setup.choice(LATER) == "" and setup.choice(LATER, quick=True) == "off"
    quick = replace(setup, test="on", quick_test_modes=("Shipping|x64",))
    assert quick.choice(TEST, quick=True) == "on"
    assert quick.wanted(TEST, quick=True) == ("Shipping|x64",)


def test_build_succeeds_and_keeps_its_log(cpp_repo, studio, tmp_path):
    lines, states = [], []
    report = build(order(cpp_repo, tmp_path), say=lines.append, show=states.append)
    assert report.ok, report.problems
    assert report.summary == "Build succeeded"
    assert report.compiled == 3
    assert [Path(p).name for p in report.outputs] == ["app.exe", "core.exe"]
    assert "  main.cpp" in lines and any(s.phase == "Building" for s in states)
    assert studio.name in report.studio
    assert Path(report.log).read_text("utf-8").strip() == "Build succeeded."
    assert not list((tmp_path / "logs").glob("part-*"))
    # nothing is compiled a second time
    again = build(order(cpp_repo, tmp_path))
    assert again.ok and again.compiled == 0
    assert build(order(cpp_repo, tmp_path, action="Rebuild")).compiled == 3
    saved = reports(tmp_path / "logs", cpp_repo)
    assert [r.compiled for r in saved] == [3, 0, 3]
    assert saved[1].seconds >= 0 and saved[0].modes == ["Release|x64"]


def test_several_modes_run_in_order_and_stop_at_the_first_failure(cpp_repo, studio, tmp_path):
    modes = ("Release|x86", "Shipping|x64")
    report = build(order(cpp_repo, tmp_path, modes=modes))
    assert report.ok
    starts = [line for line in report.lines if line.startswith(">")]
    assert [("x86" in s, "Shipping" in s) for s in starts] == [(True, False), (False, True)]
    (cpp_repo / "core/Buffer.cpp").write_text("#error no buffer\n")
    report = build(order(cpp_repo, tmp_path, modes=modes))
    assert not report.ok and report.failed_mode == "Release x86"
    assert sum(line.startswith(">") for line in report.lines) == 1


def test_errors_and_warnings_name_their_place(cpp_repo, studio, tmp_path):
    (cpp_repo / "app/main.cpp").write_text("int a; // WARN(possible loss of data)\n#error Broken\n")
    report = build(order(cpp_repo, tmp_path))
    assert not report.ok
    assert report.summary == "Build failed: 1 error"
    warning, error = report.problems
    assert (warning.code, warning.line, warning.name) == ("C4244", 1, "main.cpp")
    assert (error.code, error.line) == ("C1189", 2)
    assert Path(error.path) == cpp_repo / "app/main.cpp"


def test_a_test_build_leaves_the_repository_alone(cpp_repo, studio, tmp_path):
    before = {
        p: p.read_bytes() for p in cpp_repo.rglob("*") if p.is_file() and ".git" not in p.parts
    }
    status = run(cpp_repo, "status", "--porcelain", "--ignored")
    patched = (
        FileState("app/server/Session.cpp", b"#error The patch is broken\n"),
        FileState("app/New.hpp", b"#pragma once\n"),
    )
    what = order(cpp_repo, tmp_path, test=True, patched=patched)
    report = build(what)
    assert not report.ok and report.summary == "Test build failed: 1 error"
    # the message names the real folder, not the copy
    assert Path(report.problems[0].path) == cpp_repo / "app/server/Session.cpp"
    assert not any("copies" in line for line in report.lines)
    after = {
        p: p.read_bytes() for p in cpp_repo.rglob("*") if p.is_file() and ".git" not in p.parts
    }
    assert after == before
    assert run(cpp_repo, "status", "--porcelain", "--ignored") == status
    copy = folder_for(tmp_path / "copies", cpp_repo)
    assert (copy / "app/New.hpp").is_file()
    # a licensed library that Git ignores is there, build results are not
    assert (copy / "core/lib/Licensed.lib").is_file()


def test_the_next_test_compiles_only_what_changed(cpp_repo, studio, tmp_path):
    first = build(order(cpp_repo, tmp_path, test=True))
    assert first.ok and first.compiled == 3
    change = (FileState("core/Buffer.cpp", b"int Size() { return 128; }\n"),)
    second = build(order(cpp_repo, tmp_path, test=True, patched=change))
    assert second.ok and second.compiled == 1
    # the patch was applied meanwhile, so the copy already has the right file
    (cpp_repo / "core/Buffer.cpp").write_bytes(change[0].content)
    third = build(order(cpp_repo, tmp_path, test=True))
    assert third.ok and third.compiled == 0
    # and without the patch the file goes back
    (cpp_repo / "core/Buffer.cpp").write_bytes(b"int Size() { return 64; }\n")
    assert build(order(cpp_repo, tmp_path, test=True)).compiled == 1


def test_a_test_does_not_copy_results_away(cpp_repo, studio, tmp_path, monkeypatch):
    seen = []
    usual = builder.command_for
    monkeypatch.setattr(builder, "command_for", lambda *a: seen.append(usual(*a)) or seen[-1])
    build(order(cpp_repo, tmp_path, test=True))
    build(order(cpp_repo, tmp_path))
    assert "-p:PostBuildEventUseInBuild=false" in seen[0]
    assert "-p:PostBuildEventUseInBuild=false" not in seen[1]


def test_the_guard_stops_goes_on_slowly_and_names_the_file(cpp_repo, studio, tmp_path, monkeypatch):
    (cpp_repo / "app/main.cpp").write_text("// TAKE_MEMORY(260)\n")
    (cpp_repo / "app/server/Session.cpp").write_text("// TAKE_MEMORY(40)\n")
    table = "#include <array>\nstruct Slot { int A = 0; int B = 0; };\n"
    table += "inline std::array<Slot, 65536> Slots { };\n"
    (cpp_repo / "app/Table.hpp").write_text(table)
    small = guard.Allowance(200 * guard.MB, 4, 0)
    monkeypatch.setattr(guard, "allowance", lambda *a, **k: small)
    monkeypatch.setattr(guard, "is_enough", lambda allowed: True)
    report = build(order(cpp_repo, tmp_path))
    assert not report.ok and report.stopped == "memory" and report.slowed
    assert report.summary == "Build stopped: memory limit reached"
    error, hint = report.problems
    assert error.name == "main.cpp" and "more than" in error.text
    assert (hint.name, hint.line) == ("Table.hpp", 3)
    assert report.peak > small.memory


def test_one_file_at_a_time_can_still_succeed(cpp_repo, studio, tmp_path, monkeypatch):
    names = ["main.cpp", "a.cpp", "b.cpp", "c.cpp"]
    (cpp_repo / "app/app.vcxproj").write_bytes(project_text("app", names).encode("utf-8"))
    for name in names:
        (cpp_repo / "app" / name).write_text("// TAKE_MEMORY(120)\n")
    small = guard.Allowance(300 * guard.MB, 4, 0)
    monkeypatch.setattr(guard, "allowance", lambda *a, **k: small)
    monkeypatch.setattr(guard, "is_enough", lambda allowed: True)
    report = build(order(cpp_repo, tmp_path, action="Rebuild"))
    assert report.ok and report.slowed and not report.errors
    assert any("one file at a time" in line for line in report.lines)


def test_too_little_memory_does_not_even_start(cpp_repo, studio, tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "memory", lambda: guard.Memory(32 * guard.GB, guard.GB, guard.GB))
    report = build(order(cpp_repo, tmp_path))
    assert not report.ok and "memory is free" in report.problems[0].text


def test_cancelling_ends_every_program(cpp_repo, studio, tmp_path):
    (cpp_repo / "app/main.cpp").write_text("// TAKE_TIME(30)\n")
    token, found = cancel.Token(), []

    def work():
        cancel.current.set(token)
        found.append(build(order(cpp_repo, tmp_path)))

    thread = threading.Thread(target=work)
    started = time.monotonic()
    thread.start()
    time.sleep(1.2)
    token.cancel()
    thread.join(10)
    assert not thread.is_alive() and time.monotonic() - started < 8
    assert found[0].stopped == "cancelled" and found[0].summary == "Build cancelled"


def test_missing_parts_are_explained(cpp_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "installed", lambda: ())
    assert "No Visual Studio found" in build(order(cpp_repo, tmp_path)).problems[0].text
    install_studio(monkeypatch, tmp_path / "vs", ("v145",), "Visual Studio Community 2026")
    text = build(order(cpp_repo, tmp_path)).problems[0].text
    assert "Toolset v143 missing in Visual Studio Community 2026" in text
    other = Setup("app.sln", ("Release|x64",), toolset="v145")
    assert build(order(cpp_repo, tmp_path, setup=other)).ok
    gone = build(order(cpp_repo, tmp_path, modes=("Gone|x64",)))
    assert "Gone x64 is not in app.sln any more" in gone.problems[0].text


def test_the_command_for_msbuild(cpp_repo, studio, tmp_path):
    solution = read(cpp_repo / "app.sln")
    setup = Setup("app.sln", ("Shipping|x64",), arguments='-p:Extra="a b" -warnaserror')
    what = order(cpp_repo, tmp_path, setup=setup)
    log = tmp_path / "a;b.log"
    command = builder.command_for(what, solution, Mode("Shipping", "x64"), studio, 6, log)
    assert command[:3] == [str(studio.msbuild), str(cpp_repo / "app.sln"), "-t:Build"]
    assert "-p:Configuration=Shipping" in command and "-p:Platform=x64" in command
    assert "-p:CL_MPCount=6" in command and "-m:2" in command and "-nr:false" in command
    assert command[-2:] == ["-p:Extra=a b", "-warnaserror"]
    assert any("a%3Bb.log;Verbosity=normal" in part for part in command)


def test_a_program_after_the_build(cpp_repo, studio, tmp_path):
    note = tmp_path / "result.txt"
    script = tmp_path / "after.py"
    script.write_text("import sys; open(sys.argv[1], 'w').write('|'.join(sys.argv[2:]))")
    after = f'"{sys.executable}" "{script}" "{note}" {{output}} {{configuration}} "{{repository}}"'
    setup = Setup("app.sln", ("Release|x64",), after=after)
    assert build(order(cpp_repo, tmp_path, setup=setup)).ok
    output, configuration, repository = note.read_text().split("|")
    assert Path(output).name == "core.exe" and configuration == "Release"
    assert Path(repository) == cpp_repo
    # with nothing to compile the result of the build before is used
    note.unlink()
    assert build(order(cpp_repo, tmp_path, setup=setup)).ok and note.is_file()
    # not in a test, which must have no effect outside its copy
    note.unlink()
    assert build(order(cpp_repo, tmp_path, setup=setup, test=True)).ok and not note.exists()
    failing = replace(setup, after=f'"{sys.executable}" -c "raise SystemExit(3)"')
    report = build(order(cpp_repo, tmp_path, setup=failing))
    assert not report.ok and "ended with code 3" in report.problems[-1].text


def test_a_program_runs_only_for_its_configurations(cpp_repo, studio, tmp_path):
    note = tmp_path / "note"
    after = f"\"{sys.executable}\" -c \"open(r'{note}', 'a').write('{{configuration}} ')\""
    setup = Setup("app.sln", ("Release|x64", "Shipping|x64"), after=after)
    assert build(order(cpp_repo, tmp_path, setup=setup)).ok
    assert note.read_text() == "Release Shipping "
    note.unlink()
    only = replace(setup, after_modes=("Shipping|x64",))
    assert build(order(cpp_repo, tmp_path, setup=only)).ok and note.read_text() == "Shipping "


def test_variables_reach_every_program_of_a_build(monkeypatch):
    monkeypatch.setenv("TOOL_FOLDER", "old")
    options = Options(variables=("tool_folder = C:\\Tools\\x=1", "", "broken", "=none"))
    env = builder.environment(options)
    assert env["tool_folder"] == "C:\\Tools\\x=1" and "TOOL_FOLDER" not in env
    assert "" not in env and "broken" not in env


@pytest.mark.skipif(sys.platform == "win32", reason="the folder has a name only Linux allows")
def test_a_path_with_backslashes_is_only_a_path(tmp_path, monkeypatch):
    """Every path on Windows has them, and as part of a pattern they are an error."""
    root = tmp_path / "C:\\Users\\Projects\\1"
    root.mkdir()
    fill(root)
    install_studio(monkeypatch, tmp_path / "studio")
    facts = look_at(root, Setup("app.sln", ("Release|x64",)), Options())
    assert facts.solution is not None and facts.problem == ""


def test_old_reports_are_dropped(cpp_repo, studio, tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "KEPT_REPORTS", 2)
    for _ in range(4):
        build(order(cpp_repo, tmp_path))
        time.sleep(1.01)
    folder = builder.reports_folder(tmp_path / "logs", cpp_repo)
    assert len(list(folder.glob("*.json"))) == len(list(folder.glob("*.log"))) == 2
    (folder / "99999999.json").write_text("{broken")
    assert len(reports(tmp_path / "logs", cpp_repo, 9)) == 2


@pytest.mark.parametrize("name", ["lib/other/x.sln", "node_modules/a/b.sln", "third_party/z.sln"])
def test_foreign_solutions_come_last(cpp_repo, name):
    target = cpp_repo / name
    target.parent.mkdir(parents=True)
    target.write_bytes((cpp_repo / "app.sln").read_bytes())
    found = find(cpp_repo)
    assert found[0] == cpp_repo / "app.sln"
    assert (target in found) == ("node_modules" not in name)
