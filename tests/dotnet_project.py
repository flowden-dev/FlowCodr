"""A solution for .NET with a program, a library and tests, for tests of this tool.

The packages of xunit and others come from a server that not every computer reaches. So the tests
in here have a tiny framework of their own, which speaks to `dotnet test` as the large ones do."""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

GUIDS = {
    "App": "{11111111-1111-1111-1111-111111111111}",
    "Lib": "{22222222-2222-2222-2222-222222222222}",
    "Tests": "{33333333-3333-3333-3333-333333333333}",
}
PROGRAM = """using Hub;

var limit = Limits.Check(args.Length);
Console.WriteLine($"limit {limit}");
if (args.Length > 0 && args[0] == "crash")
{
    Limits.Fail(args[0]);
}
return 0;
"""
LIBRARY = """namespace Hub;

public static class Limits
{
    public static int Check(int value)
    {
        return value < 0 ? 0 : value;
    }

    public static void Fail(string reason)
    {
        throw new InvalidOperationException($"no {reason}");
    }
}
"""
TESTS = """namespace Hub.Tests;

public class LimitTests
{
    [Fact]
    public void KeepsValues()
    {
        Assert.Equal(3, Limits.Check(3));
    }

    [Fact]
    public void NeverNegative()
    {
        Assert.Equal(0, Limits.Check(-2));
    }
}
"""
FRAMEWORK = """using System.Diagnostics;
using System.Reflection;
using Microsoft.VisualStudio.TestPlatform.ObjectModel;
using Microsoft.VisualStudio.TestPlatform.ObjectModel.Adapter;
using Microsoft.VisualStudio.TestPlatform.ObjectModel.Logging;

namespace Hub.Tests;

[AttributeUsage(AttributeTargets.Method)]
public sealed class FactAttribute : Attribute { }

public static class Assert
{
    [StackTraceHidden]
    public static void Equal<T>(T expected, T actual)
    {
        if (!Equals(expected, actual))
            throw new Exception($"Expected {expected}, was {actual}");
    }
}

[FileExtension(".dll")]
[DefaultExecutorUri(Address)]
[ExtensionUri(Address)]
public class Runner : ITestDiscoverer, ITestExecutor
{
    public const string Address = "executor://hub";

    static IEnumerable<(MethodInfo Method, TestCase Case)> Find(IEnumerable<string> sources) =>
        from source in sources
        from type in Assembly.LoadFrom(source).GetTypes()
        from method in type.GetMethods()
        where method.GetCustomAttribute<FactAttribute>() != null
        select (method, new TestCase($"{type.FullName}.{method.Name}", new Uri(Address), source));

    public void DiscoverTests(IEnumerable<string> sources, IDiscoveryContext context,
        IMessageLogger logger, ITestCaseDiscoverySink sink)
    {
        foreach (var (_, test) in Find(sources)) sink.SendTestCase(test);
    }

    public void RunTests(IEnumerable<TestCase>? tests, IRunContext? context, IFrameworkHandle? handle)
        => RunTests(tests!.Select(test => test.Source).Distinct(), context, handle);

    public void RunTests(IEnumerable<string>? sources, IRunContext? context, IFrameworkHandle? handle)
    {
        foreach (var (method, test) in Find(sources!))
        {
            var result = new TestResult(test) { Outcome = TestOutcome.Passed };
            try { method.Invoke(Activator.CreateInstance(method.DeclaringType!), null); }
            catch (TargetInvocationException problem)
            {
                result.Outcome = TestOutcome.Failed;
                result.ErrorMessage = problem.InnerException!.Message;
                result.ErrorStackTrace = problem.InnerException!.StackTrace;
            }
            handle!.RecordResult(result);
        }
    }

    public void Cancel() { }
}
"""
SDK = (
    '<Project Sdk="Microsoft.NET.Sdk">\n\n  <PropertyGroup>\n{}  </PropertyGroup>\n{}\n</Project>\n'
)


def git(root: Path, *arguments: str) -> bytes:
    name = ("-c", "user.name=Ada", "-c", "user.email=ada@example.invalid")
    return subprocess.run(
        ["git", *name, "-c", "core.autocrlf=false", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout


def commit(root: Path):
    """Everything in a folder as one commit, and the repository for it when there is none."""
    if not (root / ".git").exists():
        git(root, "init", "-q", "-b", "main")
    git(root, "add", ".")
    git(root, "commit", "-qm", "step")


@lru_cache(maxsize=1)
def sdk() -> Path | None:
    """The folder of the newest .NET SDK of this computer, or None."""
    program = shutil.which("dotnet")
    if program is None:
        return None
    answer = subprocess.run(
        [program, "--list-sdks"], capture_output=True, text=True, check=False, timeout=60
    )
    rows = [row.partition(" [") for row in answer.stdout.splitlines()]
    places = [Path(place.rstrip("]")) / version for version, _, place in rows if place]
    return places[-1] if places else None


def framework() -> str:
    """The name of the framework that belongs to the SDK, such as net10.0."""
    found = sdk()
    return f"net{found.name.split('.')[0]}.0" if found else "net10.0"


def project(*values: str, items: str = "") -> str:
    rows = "".join(
        f"    {row}\n" for row in (f"<TargetFramework>{framework()}</TargetFramework>", *values)
    )
    return SDK.format(rows, f"\n  <ItemGroup>\n{items}  </ItemGroup>\n" if items else "")


def solution_text(names=("App", "Lib", "Tests")) -> str:
    kind = "{9A19103F-16F7-4668-BE54-9A1E7A4F7556}"
    modes = ("Debug|Any CPU", "Release|Any CPU")
    rows = ["", "Microsoft Visual Studio Solution File, Format Version 12.00"]
    rows += ["# Visual Studio Version 17", "VisualStudioVersion = 17.0.31903.59"]
    for name in names:
        rows += [
            f'Project("{kind}") = "{name}", "{name}\\{name}.csproj", "{GUIDS[name]}"',
            "EndProject",
        ]
    rows += ["Global", "\tGlobalSection(SolutionConfigurationPlatforms) = preSolution"]
    rows += [f"\t\t{mode} = {mode}" for mode in modes]
    rows += ["\tEndGlobalSection", "\tGlobalSection(ProjectConfigurationPlatforms) = postSolution"]
    rows += [
        f"\t\t{GUIDS[name]}.{mode}.{what} = {mode}"
        for name in names
        for mode in modes
        for what in ("ActiveCfg", "Build.0")
    ]
    rows += ["\tEndGlobalSection", "EndGlobal", ""]
    return "\r\n".join(rows)


def fill(root: Path, tests: bool = True) -> Path:
    """Write the solution into a folder."""
    names = ("App", "Lib", "Tests") if tests else ("App", "Lib")
    nullable = "<Nullable>enable</Nullable>", "<ImplicitUsings>enable</ImplicitUsings>"
    library = '    <ProjectReference Include="..\\Lib\\Lib.csproj" />\n'
    files = {
        "Hub.sln": solution_text(names),
        "Lib/Lib.csproj": project(*nullable),
        "Lib/Limits.cs": LIBRARY,
        "App/App.csproj": project("<OutputType>Exe</OutputType>", *nullable, items=library),
        "App/Program.cs": PROGRAM,
        ".gitignore": "bin/\nobj/\n",
    }
    if tests:
        place = os.fspath(sdk() or Path("sdk"))
        # the program that runs the tests usually comes with a package as well
        names = ["testhost", "Newtonsoft.Json"]
        names += sorted(
            path.stem
            for pattern in (
                "Microsoft.TestPlatform.*.dll",
                "Microsoft.VisualStudio.TestPlatform.*.dll",
            )
            for path in Path(place).glob(pattern)
        )
        model = "".join(
            f'    <Reference Include="{name}" HintPath="{place}/{name}.dll" />\n' for name in names
        )
        # the runner only looks for tests in files with this ending
        own = "<AssemblyName>Hub.TestAdapter</AssemblyName>", "<IsTestProject>true</IsTestProject>"
        own += ("<GenerateRuntimeConfigurationFiles>true</GenerateRuntimeConfigurationFiles>",)
        files["Tests/Tests.csproj"] = project(*nullable, *own, items=library + model)
        files["Tests/LimitTests.cs"] = TESTS
        files["Tests/Framework.cs"] = FRAMEWORK
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(text.encode("utf-8"))
    return root
