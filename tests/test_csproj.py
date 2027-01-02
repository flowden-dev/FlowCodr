"""Settings of projects for .NET: read as MSBuild does, and changed without touching the rest."""

import pytest

from flowcodr.catalog import SHARP_SETTINGS, Setting
from flowcodr.csproj import PACKAGE, SharpProject
from flowcodr.solution import Mode, project_file
from flowcodr.vcxproj import ProjectError

DEBUG, RELEASE = Mode("Debug", "AnyCPU"), Mode("Release", "AnyCPU")
S = {setting.name: setting for setting in SHARP_SETTINGS.values()}
PLAIN = """<Project Sdk="Microsoft.NET.Sdk">

  <PropertyGroup>
    <TargetFramework>net10.0</TargetFramework>
    <OutputType>Exe</OutputType>
  </PropertyGroup>

  <ItemGroup>
    <PackageReference Include="Serilog" Version="4.1.0" />
    <ProjectReference Include="..\\Lib\\Lib.csproj" />
  </ItemGroup>

</Project>
"""
OLD = """<?xml version="1.0" encoding="utf-8"?>
<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup>
    <Configuration Condition=" '$(Configuration)' == '' ">Debug</Configuration>
    <OutputType>Library</OutputType>
    <ProjectTypeGuids>{3AC096D0-A1C2-E12C-1390-A8335801FDAB};{FAE04EC0}</ProjectTypeGuids>
  </PropertyGroup>
  <PropertyGroup Condition=" '$(Configuration)|$(Platform)' == 'Debug|AnyCPU' ">
    <Optimize>false</Optimize>
    <OutputPath>bin\\Debug\\</OutputPath>
  </PropertyGroup>
  <PropertyGroup Condition=" '$(Configuration)|$(Platform)' == 'Release|AnyCPU' ">
    <Optimize>true</Optimize>
    <OutputPath>..\\..\\shared\\</OutputPath>
  </PropertyGroup>
  <ItemGroup>
    <Reference Include="Tool"><HintPath>..\\packages\\Tool.1.0\\lib\\Tool.dll</HintPath></Reference>
    <Compile Include="A.cs;..\\Common\\B.cs" />
  </ItemGroup>
</Project>
"""


def project(text=PLAIN, **more):
    return SharpProject(text.encode(), "App.csproj", **more)


def text_of(file):
    return file.data.decode()


def test_what_a_project_says_about_itself():
    file = project()
    assert file.modern and file.is_program and not file.is_test
    assert file.modes == (DEBUG, RELEASE) and file.packages == {"Serilog": "4.1.0"}
    assert file.value(S["TargetFramework"], DEBUG).text == "net10.0"
    assert file.value(S["TargetFramework"], DEBUG).own
    assert file.value(S["Nullable"], DEBUG) is None
    old = project(OLD)
    assert not old.modern and old.is_test and not old.is_program
    assert old.modes == (DEBUG, RELEASE)
    assert [old.value(S["Optimize"], m).text for m in old.modes] == ["false", "true"]


@pytest.mark.parametrize(
    "inside, tests, program",
    [
        ('<ItemGroup><PackageReference Include="xunit.v3" Version="3" /></ItemGroup>', True, False),
        ('<ItemGroup><PackageReference Include="MSTest" Version="3" /></ItemGroup>', True, False),
        ("<PropertyGroup><IsTestProject>true</IsTestProject></PropertyGroup>", True, False),
        (
            "<PropertyGroup><IsTestProject>false</IsTestProject></PropertyGroup>"
            '<ItemGroup><PackageReference Include="xunit" Version="2" /></ItemGroup>',
            False,
            False,
        ),
        ("<PropertyGroup><OutputType>WinExe</OutputType></PropertyGroup>", False, True),
        ("<PropertyGroup><OutputType>Library</OutputType></PropertyGroup>", False, False),
    ],
)
def test_kinds_of_projects(inside, tests, program):
    file = project(f'<Project Sdk="Microsoft.NET.Sdk">{inside}</Project>')
    assert (file.is_test, file.is_program) == (tests, program)


@pytest.mark.parametrize(
    "head",
    [
        '<Project Sdk="Microsoft.NET.Sdk.Web">',
        '<Project><Sdk Name="Microsoft.NET.Sdk.Web" />',
        '<Project><Import Project="Sdk.props" Sdk="Microsoft.NET.Sdk.Web/10.0" />',
    ],
)
def test_a_web_project_is_a_program_without_saying_so(head):
    file = project(f"{head}</Project>")
    assert file.sdk == "Microsoft.NET.Sdk.Web" and file.is_program


def test_own_configurations():
    text = PLAIN.replace(
        "<OutputType>", "<Configurations>Debug;Release;Profile</Configurations>\n    <OutputType>"
    )
    assert [m.configuration for m in project(text).modes] == ["Debug", "Release", "Profile"]


def test_one_value_for_everything_is_one_line():
    file = project().changed_for(S["Nullable"], (DEBUG, RELEASE), "enable")
    assert text_of(file) == PLAIN.replace(
        "<OutputType>Exe</OutputType>\n",
        "<OutputType>Exe</OutputType>\n    <Nullable>enable</Nullable>\n",
    )
    again = file.changed_for(S["Nullable"], file.modes, "warnings")
    assert text_of(again) == text_of(file).replace("enable", "warnings")
    assert text_of(again.changed_for(S["Nullable"], file.modes, None)) == PLAIN


def test_one_configuration_gets_a_group_of_its_own():
    file = project().changed_for(S["DefineConstants"], (DEBUG,), "$(DefineConstants);FAST")
    assert "'$(Configuration)' == 'Debug'" in text_of(file)
    assert file.value(S["DefineConstants"], RELEASE) is None
    more = file.changed_for(S["Optimize"], (DEBUG,), "true")
    assert text_of(more).count("<PropertyGroup Condition") == 1, "the same group"
    assert more.value(S["Optimize"], DEBUG).text == "true"
    # a value for all takes the place of the one for Debug
    every = more.changed_for(S["Optimize"], more.modes, "false")
    assert [every.value(S["Optimize"], m).text for m in every.modes] == ["false", "false"]
    assert text_of(every).count("<Optimize>") == 1


def test_undo_leaves_no_trace():
    before = project(PLAIN.replace("<OutputType>", "<Nullable>enable</Nullable>\n    <OutputType>"))
    setting = S["Nullable"]
    one = before.changed_for(setting, (DEBUG,), "disable")
    assert one.value(setting, RELEASE).text == "enable"
    assert one.restored(setting, (DEBUG,), before).value(setting, DEBUG).text == "enable"
    every = before.changed_for(setting, before.modes, "disable")
    assert every.restored(setting, before.modes, before).data == before.data


def test_the_older_form_keeps_its_conditions():
    file = project(OLD).changed_for(S["Optimize"], (DEBUG,), "true")
    assert text_of(file) == OLD.replace("<Optimize>false", "<Optimize>true")
    file = project(OLD).changed_for(S["NoWarn"], (RELEASE,), "1591")
    head, _, tail = text_of(file).partition("'Release|AnyCPU'")
    assert "1591" in tail and "1591" not in head


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_bytes_stay_as_they_are(newline):
    data = b"\xef\xbb\xbf" + PLAIN.replace("\n", newline).encode()
    file = SharpProject(data, "App.csproj").changed_for(S["Version"], (DEBUG, RELEASE), "1.2 & 3")
    assert file.data.startswith(b"\xef\xbb\xbf<Project") and b"1.2 &amp; 3" in file.data
    lines = file.data.split(b"\n")
    assert all(line.endswith(b"\r") for line in lines[:-1]) == (newline == "\r\n")
    assert file.value(S["Version"], DEBUG).text == "1.2 & 3"


def test_files_for_all_projects(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "Directory.Build.props").write_text(
        "<Project><PropertyGroup><Nullable>enable</Nullable>"
        "<TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>"
    )
    (tmp_path / "Directory.Packages.props").write_text(
        '<Project><ItemGroup><PackageVersion Include="Serilog" Version="4.3.0" /></ItemGroup>'
        "</Project>"
    )
    (tmp_path / "App").mkdir()
    path = tmp_path / "App/App.csproj"
    path.write_text(PLAIN.replace(' Version="4.1.0"', ""))
    file = project_file(path)
    value = file.value(S["Nullable"], DEBUG)
    assert (value.text, value.own) == ("enable", False)
    assert file.value(S["TargetFramework"], DEBUG).text == "net10.0", "its own goes first"
    package = Setting("Serilog", "Serilog", PACKAGE)
    assert file.value(package, DEBUG).text == "4.3.0"
    own = file.changed_for(package, file.modes, "5.0.0")
    assert 'Include="Serilog" VersionOverride="5.0.0" />' in text_of(own)


def test_nothing_above_the_repository_counts(tmp_path):
    (tmp_path / "Directory.Build.props").write_text(
        "<Project><PropertyGroup><Nullable>enable</Nullable></PropertyGroup></Project>"
    )
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "App.csproj").write_text(PLAIN)
    assert project_file(repo / "App.csproj").value(S["Nullable"], DEBUG) is None


def test_packages_are_changed_added_and_removed():
    file, modes = project(), (DEBUG, RELEASE)
    package = Setting("Serilog", "Serilog", PACKAGE)
    newer = file.changed_for(package, modes, "4.2.0")
    assert text_of(newer) == PLAIN.replace("4.1.0", "4.2.0")
    more = file.changed_for(Setting("NUnit", "NUnit", PACKAGE), modes, "4.*")
    row = '    <PackageReference Include="NUnit" Version="4.*" />\n'
    assert text_of(more) == PLAIN.replace('"4.1.0" />\n', f'"4.1.0" />\n{row}')
    assert [s.name for s in more.others()] == ["Serilog", "NUnit"]
    assert "Serilog" not in text_of(file.changed_for(package, modes, None))
    gone = Setting("Nothing", "Nothing", PACKAGE)
    assert file.changed_for(gone, modes, None) is file


def test_the_first_package_gets_a_group():
    bare = '<Project Sdk="Microsoft.NET.Sdk">\n\n  <PropertyGroup />\n\n</Project>\n'
    file = project(bare).changed_for(Setting("A", "A", PACKAGE), (DEBUG, RELEASE), "1.0")
    assert file.packages == {"A": "1.0"}
    with pytest.raises(ProjectError, match="no place"):
        project('<Project Sdk="Microsoft.NET.Sdk" />').changed_for(
            Setting("A", "A", PACKAGE), (DEBUG, RELEASE), "1.0"
        )


def test_a_version_in_a_row_of_its_own():
    text = PLAIN.replace(' Version="4.1.0" />', "><Version>4.1.0</Version></PackageReference>")
    file = project(text)
    assert file.packages == {"Serilog": "4.1.0"}
    newer = file.changed_for(Setting("Serilog", "Serilog", PACKAGE), file.modes, "4.2.0")
    assert text_of(newer) == text.replace("4.1.0", "4.2.0")


def test_paths_that_a_copy_would_miss():
    paths = project(OLD).outside_paths()
    assert "..\\..\\shared\\" in paths and "..\\Common\\B.cs" in paths and "A.cs" in paths
    assert "..\\packages\\Tool.1.0\\lib\\Tool.dll" in paths


@pytest.mark.parametrize(
    "task, outside",
    [
        (
            '<Exec Command="xcopy /y &quot;$(TargetPath)&quot; &quot;C:\\Game\\bin&quot;" />',
            "C:\\Game\\bin",
        ),
        ('<Exec Command="copy $(TargetPath) ..\\..\\out\\" />', "..\\..\\out\\"),
        ('<Copy SourceFiles="a" DestinationFolder="D:\\drop" />', "D:\\drop"),
        ('<Exec Command="&quot;C:\\Tools\\sign.exe&quot; $(TargetPath)" />', ""),
    ],
)
def test_a_target_that_copies_the_result_away(task, outside):
    """No option keeps MSBuild from running it, so a test in a copy would write there."""
    text = PLAIN.replace(
        "</Project>", f'<Target Name="Ship" AfterTargets="Build">{task}</Target></Project>'
    )
    paths = [path for path in project(text).outside_paths() if path != "..\\Lib\\Lib.csproj"]
    assert paths == ([outside] if outside else [])


def test_a_file_that_is_no_project():
    with pytest.raises(ProjectError):
        _ = project("<Project").sdk


def test_every_setting_has_one_name_and_its_usual_value_is_a_choice():
    assert len(S) == len(SHARP_SETTINGS)
    for setting in S.values():
        values = {value.casefold() for value, _ in setting.choices}
        assert not values or not setting.usual or setting.usual.casefold() in values, setting.name
