"""Solutions, projects, installations of Visual Studio and the copy a patch is tested in."""

import json
import os
from pathlib import Path

import pytest
from conftest import run
from cpp_project import project_text, solution_text

from flowcodr import testcopy, toolchain
from flowcodr.builder import proposed, solutions
from flowcodr.buildmodel import Setup
from flowcodr.catalog import CATALOG, SETTINGS, join_list, split_list
from flowcodr.engine import FileState
from flowcodr.solution import Mode, SolutionError, find, read, suggested
from flowcodr.toolchain import Studio, ToolError, choose
from flowcodr.vcxproj import ProjectError, ProjectFile

RELEASE = Mode("Release", "x64")
WARNINGS = SETTINGS["ClCompile/WarningLevel"]
DEFINES = SETTINGS["ClCompile/PreprocessorDefinitions"]


# solutions


def test_a_solution_knows_what_each_mode_builds(cpp_repo):
    solution = read(cpp_repo / "app.sln")
    assert solution.major == 17
    assert [project.name for project in solution.projects] == ["app", "core"]
    # solutions say x86 where projects say Win32
    mode = solution.find_mode("release|win32")
    assert mode == Mode("Release", "x86")
    assert [str(chosen) for _, chosen in solution.built(mode)] == ["Release Win32"] * 2


def test_a_project_that_a_mode_leaves_out(tmp_path):
    text = solution_text().replace(
        "\t\t{11111111-0000-4000-8000-000000000002}.Release|x64.Build.0 = Release|x64\r\n", ""
    )
    (tmp_path / "app.sln").write_bytes(text.encode())
    solution = read(tmp_path / "app.sln")
    assert [project.name for project, _ in solution.built(RELEASE)] == ["app"]


def test_the_new_solution_format(cpp_repo):
    (cpp_repo / "app.slnx").write_text(
        """<Solution>
  <Configurations>
    <BuildType Name="Debug" /><BuildType Name="Release" />
    <Platform Name="x64" /><Platform Name="x86" />
  </Configurations>
  <Project Path="app/app.vcxproj" Id="11111111-0000-4000-8000-000000000001" />
  <Folder Name="/libraries/">
    <Project Path="core\\core.vcxproj"><Build Solution="Debug|*" Project="false" /></Project>
  </Folder>
</Solution>"""
    )
    solution = read(cpp_repo / "app.slnx")
    assert [str(mode) for mode in solution.modes] == [
        "Debug x64",
        "Debug x86",
        "Release x64",
        "Release x86",
    ]
    assert all(project.path.is_file() for project in solution.projects)
    assert [p.name for p, _ in solution.built(Mode("Debug", "x64"))] == ["app"]
    built = solution.built(Mode("Release", "x86"))
    assert [str(mode) for _, mode in built] == ["Release Win32"] * 2


@pytest.mark.parametrize(
    ("name", "text"),
    [("a.sln", "hello"), ("a.slnx", "<Solution>"), ("a.slnx", "<Other/>"), ("a.txt", "")],
)
def test_other_files_are_no_solutions(tmp_path, name, text):
    (tmp_path / name).write_text(text)
    with pytest.raises(SolutionError):
        read(tmp_path / name)


def test_a_project_without_a_solution_is_found(repo):
    (repo / "tool").mkdir()
    (repo / "tool/tool.vcxproj").write_bytes(project_text("tool", ["main.cpp"]).encode())
    assert find(repo) == [repo / "tool/tool.vcxproj"]
    solution = read(repo / "tool/tool.vcxproj")
    assert suggested(solution) == RELEASE
    assert [str(m) for _, m in solution.built(RELEASE)] == ["Release x64"]


# project files


@pytest.fixture
def project():
    return ProjectFile(project_text("app", ["main.cpp"]).encode())


def test_a_change_touches_one_line(project):
    changed = project.changed(WARNINGS, RELEASE, "Level1")
    before, after = project.data.split(b"\r\n"), changed.data.split(b"\r\n")
    assert len(before) == len(after)
    assert [b for a, b in zip(before, after, strict=True) if a != b] == [
        b"      <WarningLevel>Level1</WarningLevel>"
    ]
    assert changed.value(WARNINGS, RELEASE).text == "Level1"
    assert changed.value(WARNINGS, Mode("Release", "Win32")).text == "Level3"
    assert changed.changed(WARNINGS, RELEASE, "Level4").data == project.data


def test_every_setting_can_be_set_and_taken_back(project):
    for setting in SETTINGS.values():
        value = setting.choices[0][0] if setting.choices else "Some<&>Value"
        for mode in project.modes:
            before = project.own_text(setting, mode)
            changed = project.changed(setting, mode, value)
            assert changed.value(setting, mode).text == value, setting.key
            back = changed.changed(setting, mode, before)
            assert back.own_text(setting, mode) == before, setting.key
            others = [m for m in project.modes if m != mode]
            if setting.place != "Globals":
                for other in others:
                    assert changed.value(setting, other) == project.value(setting, other)


def test_values_from_a_shared_group_are_not_own(project):
    folder = SETTINGS["/OutDir"]
    value = project.value(folder, RELEASE)
    assert value.text == "$(SolutionDir)build\\$(Configuration)\\" and not value.own
    changed = project.changed(folder, RELEASE, "out\\")
    assert changed.value(folder, RELEASE).own
    assert changed.value(folder, Mode("Debug", "x64")) == value


def test_lists_keep_what_they_inherit(project):
    text = project.value(DEFINES, RELEASE).text
    assert split_list(DEFINES, text) == (["NDEBUG", "_CONSOLE"], True)
    assert join_list(DEFINES, ["A", "", " B "], True) == "A;B;%(PreprocessorDefinitions)"
    assert join_list(DEFINES, ["A"], False) == "A"


@pytest.mark.parametrize("data", [b"", b"<a/>", b"<Project>", "<Project/>".encode("utf-16")])
def test_damaged_projects_are_refused(data):
    with pytest.raises(ProjectError):
        ProjectFile(data)


def test_a_file_without_a_final_newline_and_with_plain_line_ends():
    text = project_text("app", ["main.cpp"]).replace("\r\n", "\n").lstrip("\ufeff")
    changed = ProjectFile(text.encode()).changed(
        SETTINGS["Link/AdditionalDependencies"], RELEASE, "a.lib"
    )
    assert b"\r" not in changed.data and not changed.data.endswith(b"\n")
    assert b"      <AdditionalDependencies>a.lib</AdditionalDependencies>\n" in changed.data


# visual studio


def installation(base: Path, year: str, edition: str, toolsets, old: bool = False) -> Path:
    folder = base / "Microsoft Visual Studio" / year / edition
    program = folder / ("MSBuild/15.0/Bin" if old else "MSBuild/Current/Bin") / "MSBuild.exe"
    program.parent.mkdir(parents=True)
    program.write_bytes(b"")
    place = (
        "Common7/IDE/VC/VCTargets/Platforms/x64/PlatformToolsets"
        if old
        else "MSBuild/Microsoft/VC/v170/Platforms/x64/PlatformToolsets"
    )
    for name in toolsets:
        (folder / place / name).mkdir(parents=True)
    return folder


@pytest.fixture
def programs(tmp_path, monkeypatch):
    for name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        monkeypatch.setenv(name, str(tmp_path))
    return tmp_path


def test_every_version_since_2017_is_found(programs):
    installation(programs, "2017", "Community", ["v141"], old=True)
    installation(programs, "2022", "BuildTools", ["v143"])
    installation(programs, "2022", "Community", ["v143", "v142"])
    installation(programs, "2026", "Professional", ["v145"])
    found = toolchain.installed()
    assert [(s.major, s.folder.name) for s in found] == [
        (18, "Professional"),
        (17, "Community"),
        (17, "BuildTools"),
        (15, "Community"),
    ] or [s.major for s in found] == [18, 17, 17, 15]
    assert found[-1].toolsets == {"v141"} and found[0].newest_toolset == "v145"


def test_the_installer_is_asked_first(programs, monkeypatch):
    folder = installation(programs, "2022", "Community", ["v143"])
    program = programs / "Microsoft Visual Studio/Installer/vswhere.exe"
    program.parent.mkdir(parents=True)
    program.write_bytes(b"")
    rows = [
        {
            "displayName": "Visual Studio Community 2022",
            "installationPath": str(folder),
            "installationVersion": "17.14.1.2",
        },
        # too old, and one that is gone
        {"installationPath": str(folder), "installationVersion": "14.0"},
        {"installationPath": str(programs / "gone"), "installationVersion": "17.0"},
        "nonsense",
    ]

    class Result:
        stdout = json.dumps(rows).encode()

    monkeypatch.setattr(toolchain.subprocess, "run", lambda *a, **k: Result())
    (studio,) = toolchain.installed()
    assert (studio.name, studio.version) == ("Visual Studio Community 2022", "17.14.1.2")


def studio(version: str, *toolsets: str) -> Studio:
    folder = Path("/vs") / version
    return Studio(f"VS {version}", version, folder, folder / "MSBuild.exe", frozenset(toolsets))


def test_the_version_that_fits_is_chosen():
    new, middle, old = studio("18.0", "v145"), studio("17.14", "v143"), studio("15.9", "v141")
    every = (new, middle, old)
    assert choose(every, {"v143"}, 17) == (middle, "")
    assert choose(every, {"v141"}, 17) == (old, "")
    # without the toolset it says so instead of choosing something else in silence
    assert choose(every, {"v142"}, 17) == (middle, "Toolset v142 missing in VS 17.14")
    assert choose(every, set(), 0) == (new, "")
    assert choose(every, {"v143"}, 17, str(new.folder)) == (new, "Toolset v143 missing in VS 18.0")
    with pytest.raises(ToolError, match="not installed any more"):
        choose(every, wanted="/gone")
    with pytest.raises(ToolError, match="Visual Studio 2017 or newer"):
        choose(())


# test copies


@pytest.fixture
def mirror(cpp_repo, engine, tmp_path):
    return testcopy.Mirror(engine.git, tmp_path / "copies", cpp_repo)


def test_the_copy_has_the_patch_and_what_git_ignores(mirror, cpp_repo):
    (cpp_repo / "notes.txt").write_text("not tracked yet")
    (cpp_repo / "build").mkdir()
    (cpp_repo / "build/old.obj").write_text("output")
    states = (FileState("app/main.cpp", b"new"), FileState("core/Buffer.cpp", None))
    result = mirror.refresh(states)
    copy = result.root
    assert (copy / "app/main.cpp").read_bytes() == b"new"
    assert not (copy / "core/Buffer.cpp").exists()
    # a licensed library is ignored by Git, but the linker needs it
    assert (copy / "core/lib/Licensed.lib").read_text() == "licensed"
    assert (copy / "notes.txt").is_file() and not (copy / "build").exists()
    assert (cpp_repo / "app/main.cpp").read_bytes() != b"new"


@pytest.mark.parametrize(
    ("path", "wanted"),
    [
        ("core/lib/Licensed.lib", True),
        ("lib/x64/Release/zlib.lib", True),
        ("build/generated/version.h", True),
        ("build/Shipping/app.dll.tool", True),
        (".venv-test/Scripts/app.exe.tool", False),
        ("build/Shipping/app.dll", False),
        ("bin/app.lib", False),
        ("x64/Release/app.lib", False),
        ("x64/Release/app.obj", False),
        (".vs/app/v17/lib/cache.h", False),
        ("build/Shipping/app.pdb", False),
    ],
)
def test_ignored_files_that_a_build_needs(path, wanted):
    assert testcopy._wanted_ignored(path) is wanted


def test_the_copy_forgets_the_last_patch(mirror, cpp_repo):
    original = (cpp_repo / "app/main.cpp").read_bytes()
    copy = mirror.refresh(
        (FileState("app/main.cpp", b"new"), FileState("app/Added.cpp", b"int a;"))
    ).root
    assert mirror.refresh().copied == 1
    assert (copy / "app/main.cpp").read_bytes() == original
    assert not (copy / "app/Added.cpp").exists()
    # nothing to do means nothing is written, so nothing is compiled again
    assert mirror.refresh().copied == 0
    run(cpp_repo, "rm", "-q", "core/Buffer.cpp")
    assert mirror.refresh().removed == 1


def test_a_folder_takes_the_place_of_a_file(mirror, cpp_repo):
    (cpp_repo / "thing").write_text("file")
    mirror.refresh()
    (cpp_repo / "thing").unlink()
    (cpp_repo / "thing").mkdir()
    (cpp_repo / "thing/inside.cpp").write_text("int a;")
    copy = mirror.refresh().root
    assert (copy / "thing/inside.cpp").is_file()


@pytest.mark.parametrize("name", ["../outside.cpp", "a/../../outside.cpp"])
def test_the_copy_never_writes_outside(mirror, tmp_path, name):
    with pytest.raises(testcopy.CopyError, match="Unsafe"):
        mirror.refresh((FileState(name, b"x"),))
    assert not list((tmp_path / "copies").rglob("outside.cpp"))


def test_a_copy_inside_of_the_repository_is_refused(cpp_repo, engine):
    with pytest.raises(testcopy.CopyError, match="inside of the repository"):
        testcopy.Mirror(engine.git, cpp_repo / "copies", cpp_repo)


def test_only_own_folders_are_deleted(mirror, tmp_path):
    copy = mirror.refresh().root
    os.chmod(copy / "app/main.cpp", 0o444)
    other = tmp_path / "copies" / "mine"
    other.mkdir()
    assert testcopy.used_space(tmp_path / "copies") > 0
    testcopy.clear(tmp_path / "copies")
    assert list((tmp_path / "copies").iterdir()) == [other]


@pytest.mark.parametrize(
    ("source", "outside"),
    [
        ("..\\..\\shared\\Common.cpp", True),
        ("..\\core\\Buffer.cpp", False),
        ("$(SolutionDir)..\\shared\\Common.cpp", True),
        ("$(SolutionDir)core\\Buffer.cpp", False),
        ("C:\\Libraries\\Common.cpp", True),
        ("$(VcpkgRoot)\\Common.cpp", False),
    ],
)
def test_projects_that_lead_outside(cpp_repo, source, outside):
    text = project_text("app", ["main.cpp", source])
    (cpp_repo / "app/app.vcxproj").write_bytes(text.encode())
    found = testcopy.leads_outside(cpp_repo, read(cpp_repo / "app.sln"))
    assert bool(found) is outside


# settings as a patch


def test_changed_files_become_a_patch(cpp_repo, engine):
    path = "app/app.vcxproj"
    file = ProjectFile.read(cpp_repo / path)
    changed = file.changed(WARNINGS, RELEASE, "Level1")
    patch = engine.patch_for(cpp_repo, {path: changed.data}, "settings.patch")
    assert (cpp_repo / path).read_bytes() == file.data
    assert [(c.path, c.added, c.removed) for c in patch.files] == [(path, 1, 1)]
    engine.apply(engine.review(cpp_repo, patch))
    assert (cpp_repo / path).read_bytes() == changed.data


def test_every_setting_can_be_changed_and_taken_back():
    text = project_text("app", ["main.cpp"]).encode("utf-8")
    before = ProjectFile(text)
    assert len(SETTINGS) == sum(len(group) for _, _, group in CATALOG) > 200
    for setting in SETTINGS.values():
        value = setting.choices[-1][0] if setting.choices else "Some & <value>"
        if before.value(setting, RELEASE) and before.value(setting, RELEASE).text == value:
            value = setting.choices[0][0]
        after = before.changed(setting, RELEASE, value)
        assert after.value(setting, RELEASE).text == value, setting.key
        if setting.place != "Globals":
            other = Mode("Debug", "x64")
            assert after.value(setting, other) == before.value(setting, other), setting.key
        back = after.changed(setting, RELEASE, before.own_text(setting, RELEASE))
        assert back.value(setting, RELEASE) == before.value(setting, RELEASE), setting.key


def test_properties_count_in_groups_with_any_label():
    text = project_text("app", ["main.cpp"])
    old = "  <PropertyGroup>\r\n    <!-- all results in one place -->"
    assert old in text
    shared = """  <PropertyGroup Label="Everything">\r
    <TargetName>tool</TargetName>\r
    <LinkIncremental>false</LinkIncremental>\r
  </PropertyGroup>\r
"""
    file = ProjectFile(text.replace(old, shared + old).encode("utf-8"))
    name = SETTINGS["/TargetName"]
    assert file.value(name, RELEASE).text == "tool"
    assert not file.value(name, RELEASE).own
    other = file.changed(name, RELEASE, "tool_raw")
    assert other.value(name, RELEASE).text == "tool_raw"
    assert other.value(name, Mode("Debug", "x64")).text == "tool"
    assert file.others() == ()


def test_a_later_group_does_not_hide_a_change():
    late = """\r
  <PropertyGroup>\r
    <TargetName>last</TargetName>\r
  </PropertyGroup>"""
    text = project_text("app", ["main.cpp"], more=late)
    name = SETTINGS["/TargetName"]
    file = ProjectFile(text.encode("utf-8")).changed(name, RELEASE, "mine")
    assert file.value(name, RELEASE).text == "mine"
    again = file.changed(name, RELEASE, "other")
    assert again.value(name, RELEASE).text == "other" and again.data.count(b"TargetName>") == 4


def test_settings_nobody_knows_are_listed():
    more = "\r\n  <PropertyGroup><VcpkgTriplet>x64-windows</VcpkgTriplet></PropertyGroup>"
    file = ProjectFile(project_text("app", ["main.cpp"], more=more).encode("utf-8"))
    (setting,) = file.others()
    assert setting.key == "/VcpkgTriplet"
    assert file.changed(setting, RELEASE, "x").value(setting, RELEASE).text == "x"


def test_lists_of_properties_inherit_in_their_own_way():
    folders, defines = SETTINGS["/IncludePath"], DEFINES
    assert join_list(folders, ["a", "b"], True) == "a;b;$(IncludePath)"
    assert split_list(folders, "a;$(IncludePath)") == (["a"], True)
    assert join_list(defines, ["A"], True) == "A;%(PreprocessorDefinitions)"


def test_solutions_of_examples_are_not_what_a_repository_builds(tmp_path):
    place = tmp_path / "examples/viewer"
    place.mkdir(parents=True)
    (place / "app.sln").write_text(solution_text(("app",)), "utf-8")
    (place / "app").mkdir()
    (place / "app/app.vcxproj").write_text(project_text("app", []), "utf-8")
    assert proposed(tmp_path) == Setup()
    # it can still be chosen
    assert solutions(tmp_path) == ["examples/viewer/app.sln"]
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n")
    assert proposed(tmp_path) == Setup("pyproject.toml", ("Tests|",))


def test_modes_that_build_nothing_are_not_offered(tmp_path):
    text = solution_text(("app",)).replace(
        "{11111111-0000-4000-8000-000000000001}.Shipping|x64.Build.0 = Shipping|x64\r\n", ""
    )
    (tmp_path / "app.sln").write_bytes(text.encode())
    solution = read(tmp_path / "app.sln")
    shipping = Mode("Shipping", "x64")
    assert shipping in solution.modes and shipping not in solution.usable


def test_a_condition_may_name_several_configurations():
    more = """\r
  <PropertyGroup Condition="'$(Configuration)'=='Debug' Or '$(Configuration)'=='Release'">\r
    <TargetName>both</TargetName>\r
  </PropertyGroup>"""
    file = ProjectFile(project_text("app", ["main.cpp"], more=more).encode("utf-8"))
    name = SETTINGS["/TargetName"]
    assert file.value(name, RELEASE).text == file.value(name, Mode("Debug", "x64")).text == "both"
    assert file.value(name, Mode("Shipping", "x64")) is None
    assert file.changed(name, RELEASE, "mine").value(name, RELEASE).text == "mine"


def test_a_setting_before_and_after_the_import_is_changed_in_both():
    more = """\r
  <PropertyGroup>\r
    <CharacterSet>MultiByte</CharacterSet>\r
  </PropertyGroup>"""
    before = ProjectFile(project_text("app", ["main.cpp"], more=more).encode("utf-8"))
    kind = SETTINGS["Configuration/CharacterSet"]
    after = before.changed(kind, RELEASE, "Unicode")
    assert after.value(kind, RELEASE).text == "Unicode"
    assert after.data.index(b"Unicode") < after.data.index(b"Microsoft.Cpp.props")
    assert after.value(kind, Mode("Debug", "x64")).text == "MultiByte"
    back = after.changed(kind, RELEASE, None)
    assert back.value(kind, RELEASE).text == "MultiByte" and b"Unicode" not in back.data
