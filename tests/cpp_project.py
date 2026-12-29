"""A small Visual Studio solution in a Git repository, with a stand-in for Visual Studio."""

from __future__ import annotations

import sys
from pathlib import Path

from flowcodr import builder, builds, buildsetup, guard, toolchain

GUIDS = {
    "app": "{11111111-0000-4000-8000-000000000001}",
    "core": "{11111111-0000-4000-8000-000000000002}",
    "viewer": "{11111111-0000-4000-8000-000000000003}",
    "render": "{11111111-0000-4000-8000-000000000004}",
}
KIND = "{8BC9CEB8-8B4A-11D0-8D11-00A0C91BC942}"
MODES = ("Debug|x86", "Debug|x64", "Release|x86", "Release|x64", "Shipping|x64")
FAKE = Path(__file__).with_name("fake_msbuild.py")


def solution_text(projects=("app", "core")) -> str:
    lines = [
        "",
        "Microsoft Visual Studio Solution File, Format Version 12.00",
        "# Visual Studio Version 17",
        "VisualStudioVersion = 17.14.36717.8",
        "MinimumVisualStudioVersion = 10.0.40219.1",
    ]
    for name in projects:
        lines.append(f'Project("{KIND}") = "{name}", "{name}\\{name}.vcxproj", "{GUIDS[name]}"')
        lines.append("EndProject")
    lines += ["Global", "\tGlobalSection(SolutionConfigurationPlatforms) = preSolution"]
    lines += [f"\t\t{mode} = {mode}" for mode in MODES]
    lines += ["\tEndGlobalSection", "\tGlobalSection(ProjectConfigurationPlatforms) = postSolution"]
    for name in projects:
        for mode in MODES:
            chosen = mode.replace("x86", "Win32")
            lines.append(f"\t\t{GUIDS[name]}.{mode}.ActiveCfg = {chosen}")
            lines.append(f"\t\t{GUIDS[name]}.{mode}.Build.0 = {chosen}")
    lines += ["\tEndGlobalSection", "EndGlobal", ""]
    return "\r\n".join(lines)


def project_text(name: str, sources, toolset: str = "v143", more: str = "") -> str:
    def group(mode: str) -> str:
        fast = "Disabled" if mode.startswith("Debug") else "MaxSpeed"
        warnings = "Level4" if mode == "Release|x64" else "Level3"
        extra = (
            "\n      <LanguageStandard>stdcpp20</LanguageStandard>" if mode == "Release|x64" else ""
        )
        return f"""  <ItemDefinitionGroup Condition="'$(Configuration)|$(Platform)'=='{mode}'">
    <ClCompile>
      <WarningLevel>{warnings}</WarningLevel>
      <Optimization>{fast}</Optimization>{extra}
      <PreprocessorDefinitions>NDEBUG;_CONSOLE;%(PreprocessorDefinitions)</PreprocessorDefinitions>
    </ClCompile>
    <Link>
      <SubSystem>Console</SubSystem>
    </Link>
  </ItemDefinitionGroup>"""

    modes = [mode.replace("x86", "Win32") for mode in MODES]
    configurations = "\n".join(
        f"""    <ProjectConfiguration Include="{mode}">
      <Configuration>{mode.split("|")[0]}</Configuration>
      <Platform>{mode.split("|")[1]}</Platform>
    </ProjectConfiguration>"""
        for mode in modes
    )
    kinds = "\n".join(
        f"""  <PropertyGroup Condition="'$(Configuration)|$(Platform)'=='{mode}'" Label="Configuration">
    <ConfigurationType>Application</ConfigurationType>
    <PlatformToolset>{toolset}</PlatformToolset>
  </PropertyGroup>"""
        for mode in modes
    )
    files = "\n".join(f'    <ClCompile Include="{source}" />' for source in sources)
    groups = "\n".join(group(mode) for mode in modes)
    text = f"""<?xml version="1.0" encoding="utf-8"?>
<Project DefaultTargets="Build" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <ItemGroup Label="ProjectConfigurations">
{configurations}
  </ItemGroup>
  <PropertyGroup Label="Globals">
    <ProjectGuid>{GUIDS.get(name, GUIDS["app"])}</ProjectGuid>
    <WindowsTargetPlatformVersion>10.0</WindowsTargetPlatformVersion>
  </PropertyGroup>
  <Import Project="$(VCTargetsPath)\\Microsoft.Cpp.Default.props" />
{kinds}
  <Import Project="$(VCTargetsPath)\\Microsoft.Cpp.props" />
  <PropertyGroup>
    <!-- all results in one place -->
    <OutDir>$(SolutionDir)build\\$(Configuration)\\</OutDir>
  </PropertyGroup>
{groups}
  <ItemGroup>
{files}
  </ItemGroup>
  <Import Project="$(VCTargetsPath)\\Microsoft.Cpp.targets" />{more}
</Project>"""
    return "\ufeff" + text.replace("\n", "\r\n")


def fill(repo: Path) -> Path:
    """Write the solution and its sources into a folder. Returns the solution."""
    files = {
        "app.sln": solution_text(),
        "app/app.vcxproj": project_text("app", ["main.cpp", "server\\Session.cpp"]),
        "core/core.vcxproj": project_text("core", ["Buffer.cpp"]),
        "app/main.cpp": '#include "Session.hpp"\n\nint main()\n{\n\treturn Run();\n}\n',
        "app/Session.hpp": "#pragma once\n\nint Run();\nint Count();\n",
        "app/server/Session.cpp": "int Run() { return 0; }\nint Count() { return 4; }\n",
        "core/Buffer.cpp": "int Size() { return 64; }\n",
        ".gitignore": "build/\r\n*.lib\r\n.vs/\r\n",
        "core/lib/Licensed.lib": "licensed",
    }
    for name, text in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    return repo / "app.sln"


def install_studio(
    monkeypatch, folder: Path, toolsets=("v143",), name="Visual Studio Community 2022"
):
    """A Visual Studio whose MSBuild is the stand-in."""
    program = folder / "MSBuild/Current/Bin/amd64/MSBuild.exe"
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_bytes(b"")
    studio = toolchain.Studio(name, "17.14.36717.8", folder, program, frozenset(toolsets))
    for module in (builder, builds, buildsetup):
        monkeypatch.setattr(module, "installed", lambda: (studio,))
    start = guard.Container.start

    def started(container, command, cwd, env):
        if Path(command[0]).name == "MSBuild.exe":
            command = [sys.executable, str(FAKE), *command[1:]]
        return start(container, command, cwd, env)

    monkeypatch.setattr(guard.Container, "start", started)
    return studio
