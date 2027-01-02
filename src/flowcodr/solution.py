"""Reads Visual Studio solutions and what they can build. Only reads, and needs no Visual Studio."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from . import cancel
from .patch import PatchError

MAX_DEPTH = 5
MAX_FOUND = 60
MAX_BYTES = 4 * 1024 * 1024
SOLUTIONS = (".sln", ".slnx")
# projects for .NET
MANAGED = (".csproj", ".fsproj", ".vbproj")
FOLDER_KIND = "{2150E333-8FDC-42A3-9474-1A3956D46DE8}"
_SKIPPED = {
    "node_modules",
    "packages",
    "vcpkg_installed",
    "bin",
    "obj",
    "out",
    "dist",
    "x64",
    "win32",
    "debug",
    "release",
    "venv",
}
# other people's code usually brings its own solution
_FOREIGN = {"lib", "libs", "third_party", "thirdparty", "3rdparty", "external", "extern", "deps"}
_FOREIGN |= {"vendor", "submodules", "dependencies"}
# a solution in here shows or tests something and is not what the repository is about
_ASIDE = {"example", "examples", "sample", "samples", "demo", "demos", "doc", "docs", "tutorial"}
_ASIDE |= {"tutorials", "test", "tests", "testing", "fixtures", "template", "templates"}


class SolutionError(PatchError):
    pass


# a mode with one of these in front of its platform builds nothing by itself: a step of a .NET
# solution with its configuration behind it, or a command of the user
STEP, COMMAND = "@", "$"


@dataclass(frozen=True, order=True)
class Mode:
    """A configuration and a platform, such as Release and x64. Or something else that can be
    started, such as the tests."""

    configuration: str
    platform: str

    def __str__(self) -> str:
        if self.command:
            return self.configuration
        name = self.platform.removeprefix(STEP)
        # every project for .NET has this one, so it says nothing
        if name.casefold().replace(" ", "") == "anycpu":
            return self.configuration
        return f"{self.configuration} {name}".strip()

    @property
    def step(self) -> bool:
        return self.platform.startswith(STEP)

    @property
    def command(self) -> bool:
        return self.platform == COMMAND

    @property
    def builds(self) -> bool:
        """A configuration of a solution, and no step or command."""
        return bool(self.platform) and not self.step and not self.command

    @property
    def key(self) -> str:
        return f"{self.configuration}|{self.platform}"

    @classmethod
    def parse(cls, text: str) -> Mode:
        configuration, _, platform = text.partition("|")
        return cls(configuration.strip(), platform.strip())


@dataclass(frozen=True)
class Project:
    name: str
    path: Path
    guid: str = ""

    @property
    def native(self) -> bool:
        return self.path.suffix.casefold() == ".vcxproj"

    @property
    def managed(self) -> bool:
        return self.path.suffix.casefold() in MANAGED


@dataclass(frozen=True)
class Solution:
    path: Path
    modes: tuple[Mode, ...]
    projects: tuple[Project, ...]
    # the version of Visual Studio that wrote it, such as 17
    major: int = 0
    # what each project does in a mode of the solution. A project that is not built is absent
    plan: dict[Mode, dict[str, Mode]] = field(default_factory=dict, compare=False)

    def built(self, mode: Mode) -> tuple[tuple[Project, Mode], ...]:
        """The projects a mode builds, each with its own configuration."""
        chosen = self.plan.get(mode, {})
        return tuple((p, chosen[p.guid or p.name]) for p in self.projects if self._key(p) in chosen)

    @property
    def usable(self) -> tuple[Mode, ...]:
        """The modes that build something. A solution may list some that build nothing."""
        return tuple(mode for mode in self.modes if self.built(mode)) or self.modes

    @staticmethod
    def _key(project: Project) -> str:
        return project.guid or project.name

    @property
    def native(self) -> bool:
        return any(project.native for project in self.projects)

    @property
    def managed(self) -> bool:
        return any(project.managed for project in self.projects)

    def find_mode(self, key: str) -> Mode | None:
        wanted = Mode.parse(key)
        return next((m for m in self.modes if _same(m, wanted)), None)


def _same(a: Mode, b: Mode) -> bool:
    return (a.configuration.casefold(), platform_key(a.platform)) == (
        b.configuration.casefold(),
        platform_key(b.platform),
    )


def platform_key(platform: str) -> str:
    """Solutions say x86 where C++ projects say Win32, and Any CPU where others say AnyCPU."""
    name = platform.casefold().replace(" ", "")
    return "x86" if name == "win32" else name


def _text(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_BYTES:
            raise SolutionError(f"{path.name} is too large.")
        data = path.read_bytes()
    except OSError as exc:
        raise SolutionError(f"{path.name} could not be read: {exc.strerror or exc}") from exc
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def _place(folder: Path, name: str) -> Path:
    return Path(os.path.normpath(folder.joinpath(*name.replace("\\", "/").split("/"))))


def read(path: Path) -> Solution:
    """A solution, or a single project that is built without one."""
    suffix = path.suffix.casefold()
    if suffix == ".sln":
        solution = _read_sln(path)
    elif suffix == ".slnx":
        solution = _read_slnx(path)
    elif suffix.endswith("proj"):
        solution = _read_project(path)
    else:
        raise SolutionError(f"{path.name} is not a solution or project.")
    if not solution.modes:
        raise SolutionError(f"{path.name} has no configurations.")
    return solution


def _read_sln(path: Path) -> Solution:
    text = _text(path)
    if "Microsoft Visual Studio Solution File" not in text[:400]:
        raise SolutionError(f"{path.name} is not a Visual Studio solution.")
    projects = []
    pattern = (
        r'(?m)^\s*Project\("(\{[^}"]+\})"\)\s*=\s*"([^"]*)"\s*,\s*"([^"]*)"\s*,\s*"(\{[^}"]+\})"'
    )
    for kind, name, place, guid in re.findall(pattern, text):
        if kind.upper() != FOLDER_KIND and place.casefold().endswith("proj"):
            projects.append(Project(name, _place(path.parent, place), guid.upper()))

    def section(name: str) -> list[tuple[str, str]]:
        found = re.search(rf"(?ms)GlobalSection\({name}\)[^\n]*\n(.*?)^\s*EndGlobalSection", text)
        rows = found[1].splitlines() if found else []
        return [(a.strip(), b.strip()) for a, sign, b in (r.partition("=") for r in rows) if sign]

    modes = tuple(
        dict.fromkeys(Mode.parse(right) for _, right in section("SolutionConfigurationPlatforms"))
    )
    by_key = {(m.configuration.casefold(), m.platform.casefold()): m for m in modes}
    active: dict[tuple[str, Mode], Mode] = {}
    plan: dict[Mode, dict[str, Mode]] = {mode: {} for mode in modes}
    for left, right in section("ProjectConfigurationPlatforms"):
        match = re.fullmatch(r"(\{[^}]+\})\.(.+?)\|(.+?)\.(ActiveCfg|Build\.0)", left)
        if not match:
            continue
        mode = by_key.get((match[2].casefold(), match[3].casefold()))
        if mode is None:
            continue
        if match[4] == "ActiveCfg":
            active[match[1].upper(), mode] = Mode.parse(right)
        else:
            plan[mode][match[1].upper()] = Mode.parse(right)
    for mode, chosen in plan.items():
        for guid in chosen:
            chosen[guid] = active.get((guid, mode), chosen[guid])
    version = re.search(r"(?m)^\s*VisualStudioVersion\s*=\s*(\d+)", text)
    comment = re.search(r"(?m)^#\s*Visual Studio (?:Version )?(\d+)", text)
    major = int((version or comment)[1]) if version or comment else 0
    return Solution(path, modes, tuple(projects), major, plan)


def _read_slnx(path: Path) -> Solution:
    try:
        root = ElementTree.fromstring(_text(path))
    except ElementTree.ParseError as exc:
        raise SolutionError(f"{path.name} is damaged: {exc}") from exc
    if root.tag != "Solution":
        raise SolutionError(f"{path.name} is not a Visual Studio solution.")
    kinds = [e.get("Name", "") for e in root.findall("Configurations/BuildType")]
    platforms = [e.get("Name", "") for e in root.findall("Configurations/Platform")]
    kinds = [k for k in kinds if k] or ["Debug", "Release"]
    platforms = [p for p in platforms if p] or ["Any CPU"]
    modes = tuple(Mode(kind, platform) for kind in kinds for platform in platforms)
    projects, plan = [], {mode: {} for mode in modes}
    for element in root.iter("Project"):
        place = element.get("Path", "")
        if not place:
            continue
        file = _place(path.parent, place)
        project = Project(element.get("DisplayName") or file.stem, file, element.get("Id", ""))
        projects.append(project)
        for mode in modes:
            chosen = _slnx_mode(element, mode, project.native)
            if chosen is not None:
                plan[mode][project.guid or project.name] = chosen
    return Solution(path, modes, tuple(projects), 0, plan)


def _slnx_mode(element, mode: Mode, native: bool) -> Mode | None:
    def rule(tag: str, usual: str) -> str:
        value = usual
        for item in element.findall(tag):
            kind, _, platform = item.get("Solution", "*|*").partition("|")
            if kind in ("*", "", mode.configuration) and platform in ("*", "", mode.platform):
                value = item.get("Project", value)
        return value

    if rule("Build", "true").casefold() == "false":
        return None
    usual = mode.platform
    if native and platform_key(usual) == "x86":
        usual = "Win32"
    return Mode(rule("BuildType", mode.configuration), rule("Platform", usual))


def project_file(path: Path):
    """The settings of a project, whatever language it is for."""
    from .csproj import SharpProject
    from .vcxproj import ProjectFile

    kind = SharpProject if path.suffix.casefold() in MANAGED else ProjectFile
    return kind.read(path)


def _read_project(path: Path) -> Solution:
    project = Project(path.stem, path)
    modes = project_file(path).modes
    plan = {mode: {project.name: mode} for mode in modes}
    return Solution(path, modes, (project,), 0, plan)


def find(root: Path) -> list[Path]:
    """Solutions of a repository, the most likely one first. Projects only without any."""
    solutions: list[Path] = []
    projects: list[Path] = []
    pending = [(root, 0)]
    while pending:
        cancel.check()
        folder, depth = pending.pop(0)
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.casefold())
        except OSError:
            continue
        for entry in entries:
            name = entry.name.casefold()
            try:
                if entry.is_dir(follow_symlinks=False):
                    if depth < MAX_DEPTH and name not in _SKIPPED and not name.startswith("."):
                        pending.append((Path(entry.path), depth + 1))
                elif name.endswith(SOLUTIONS):
                    solutions.append(Path(entry.path))
                elif name.endswith((".vcxproj", *MANAGED)):
                    projects.append(Path(entry.path))
            except OSError:
                continue
        if len(solutions) >= MAX_FOUND:
            break

    def weight(path: Path):
        parts = PurePosixPath(path.relative_to(root).as_posix()).parts
        foreign = not is_own(root, path)
        named = path.stem.casefold() != root.name.casefold()
        return foreign, len(parts), named, path.suffix.casefold() != ".sln", path.name.casefold()

    return sorted(solutions or projects, key=weight)[:MAX_FOUND]


def is_own(root: Path, path: Path) -> bool:
    """Whether a solution is what the repository is about, and no example or library in it."""
    parts = path.relative_to(root).parts[:-1]
    return not any(part.casefold() in _FOREIGN | _ASIDE for part in parts)


def suggested(solution: Solution) -> Mode:
    """The release build, for the platform Visual Studio had open last or else the one the
    projects say most about."""
    modes = [mode for mode in solution.usable if mode.builds] or list(solution.usable)
    names = [m.configuration.casefold() for m in modes]
    usual = next((name for name in names if name != "debug"), names[0])
    kind = next((k for k in ("release", "relwithdebinfo") if k in names), usual)
    choices = [m for m in modes if m.configuration.casefold() == kind]
    last = _last_used(solution)
    if last is not None:
        same = (m for m in choices if platform_key(m.platform) == platform_key(last.platform))
        if chosen := next(same, None):
            return chosen
    return max(choices, key=lambda m: (_detail(solution, m), platform_key(m.platform) == "x64"))


def _detail(solution: Solution, mode: Mode) -> int:
    from .vcxproj import ProjectFile

    size = 0
    for project, chosen in solution.built(mode)[:6]:
        if project.native:
            try:
                size += ProjectFile.read(project.path).detail(chosen)
            except (PatchError, OSError):
                continue
    return size


def _last_used(solution: Solution) -> Mode | None:
    """Visual Studio keeps the open configuration in its private file beside the solution."""
    folder = solution.path.parent / ".vs"
    for name in (solution.path.stem, solution.path.name):
        for file in sorted(folder.glob(f"{name}/v*/.suo"), reverse=True):
            try:
                if file.stat().st_size > 16 * MAX_BYTES:
                    continue
                data = file.read_bytes()
            except OSError:
                continue
            mark = data.find("ActiveCfg".encode("utf-16-le"))
            if mark < 0:
                continue
            text = data[mark : mark + 400].decode("utf-16-le", "replace")
            match = re.search(r"([\w .+-]+\|[\w .+-]+)", text[len("ActiveCfg") :])
            mode = solution.find_mode(match[1].strip(" =")) if match else None
            if mode is not None:
                return mode
    return None
