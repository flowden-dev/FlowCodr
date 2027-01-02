"""Reads and changes the settings in C# projects, and in those of F# and Visual Basic.

Works like vcxproj.py, whose way to change only the bytes of a setting it uses. What is different:
these projects hold nearly nothing, because a setting that is missing has a usual value, and one
without a condition is for every configuration."""

from __future__ import annotations

import re
from functools import cached_property
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from .catalog import SHARP, SHARP_SETTINGS, Setting
from .solution import Mode
from .vcxproj import Node, ProjectError, ProjectFile, Value, _covers, _scope, _without

PACKAGE = "PackageReference"
SHARED, VERSIONS = "Directory.Build.props", "Directory.Packages.props"
# packages and properties that make a project one with tests
_TESTS = (
    "microsoft.net.test.sdk",
    "xunit",
    "nunit",
    "mstest",
    "tunit",
    "microsoft.testing.platform",
)
_TEST_KIND = "{3AC096D0-A1C2-E12C-1390-A8335801FDAB}"
# sdks whose projects are programs without saying so
_PROGRAMS = (
    "microsoft.net.sdk.web",
    "microsoft.net.sdk.worker",
    "microsoft.net.sdk.blazorwebassembly",
)


class SharpProject(ProjectFile):
    """The content of a project for .NET."""

    catalog, settings = SHARP, SHARP_SETTINGS

    def __init__(self, data: bytes, name: str = "project", shared: tuple[ProjectFile, ...] = ()):
        super().__init__(data, name)
        # files that count for every project below their folder, the closest one first
        self.shared = shared

    @classmethod
    def read(cls, path: Path) -> SharpProject:
        own = super().read(path)
        return cls(own.data, own.name, tuple(_shared_files(path)))

    def _again(self, data: bytes) -> SharpProject:
        return SharpProject(data, self.name, self.shared)

    # what it is

    @cached_property
    def sdk(self) -> str:
        """The kind of a project in the new form. Empty for one of the .NET Framework."""
        names = [self.root.attributes.get("Sdk", "")]
        for node in self.root.children:
            if node.tag == "Sdk":
                names.append(node.attributes.get("Name", ""))
            elif node.tag == "Import":
                names.append(node.attributes.get("Sdk", ""))
        return next((name.partition("/")[0] for name in names if name), "")

    @property
    def modern(self) -> bool:
        return bool(self.sdk)

    def text(self, name: str) -> str:
        """A property as it is without a configuration."""
        found = ""
        for group in self.root.children:
            if group.tag == "PropertyGroup" and not group.attributes.get("Condition"):
                for node in group.children:
                    if node.tag == name and not node.attributes.get("Condition"):
                        found = node.text.strip()
        if not found:
            found = next((t for file in self.shared if (t := _plain(file, name))), "")
        return found

    @cached_property
    def packages(self) -> dict[str, str]:
        """The packages it asks for, with their versions. Empty where another file has them."""
        found = {}
        for node in self._items(PACKAGE):
            name = node.attributes.get("Include") or node.attributes.get("Update") or ""
            if name:
                found[name] = _version(node)
        return found

    def _items(self, tag: str):
        for group in self.root.children:
            if group.tag == "ItemGroup":
                yield from (node for node in group.children if node.tag == tag)

    @property
    def is_test(self) -> bool:
        told = self.text("IsTestProject").casefold()
        if told in ("true", "false"):
            return told == "true"
        names = [name.casefold() for name in self.packages]
        names += [n.attributes.get("Include", "").casefold() for n in self._items("Reference")]
        names.append(self.sdk.casefold())
        if any(name.startswith(_TESTS) for name in names):
            return True
        return _TEST_KIND in self.text("ProjectTypeGuids").upper()

    @property
    def is_program(self) -> bool:
        kind = self.text("OutputType").casefold()
        if kind:
            return kind in ("exe", "winexe", "appcontainerexe")
        return self.sdk.casefold() in _PROGRAMS

    @cached_property
    def modes(self) -> tuple[Mode, ...]:
        """The configurations, and the usual two where it names none."""
        names = _listed(self.text("Configurations"))
        platforms = _listed(self.text("Platforms")) or ["AnyCPU"]
        if not names:
            # the older form only has the conditions of its groups
            scopes = [_scope(g.attributes.get("Condition", "")) for g in self.root.children]
            pairs = [s for s in scopes if s and s[0]]
            names = list(dict.fromkeys(configuration for configuration, _ in pairs))
            names += [name for name in ("Debug", "Release") if name not in names]
            own = list(dict.fromkeys(platform for _, platform in pairs if platform))
            platforms = own or platforms
        return tuple(Mode(name, platform) for name in names for platform in platforms)

    # reading

    def value(self, setting: Setting, mode: Mode) -> Value | None:
        if setting.place == PACKAGE:
            return self._package(setting.name)
        value = super().value(setting, mode)
        if value is not None:
            # nobody writes a configuration to these, so everything in the file is a choice
            return Value(value.text, True)
        for file in self.shared:
            if (found := ProjectFile.value(file, setting, mode)) is not None:
                return Value(found.text, False)
        return None

    def own_text(self, setting: Setting, mode: Mode) -> str | None:
        if setting.place == PACKAGE:
            return self.packages.get(setting.name)
        value = super().value(setting, mode)
        return value.text if value else None

    def _package(self, name: str) -> Value | None:
        if name not in self.packages:
            return None
        if self.packages[name]:
            return Value(self.packages[name], True)
        for file in self.shared:
            for group in file.root.children:
                for node in group.children if group.tag == "ItemGroup" else ():
                    if node.tag == "PackageVersion" and node.attributes.get("Include") == name:
                        return Value(_version(node), False)
        return Value("", True)

    def others(self) -> tuple[Setting, ...]:
        """The packages first, then what the catalog does not know."""
        names = [Setting(name, name, PACKAGE) for name in self.packages]
        return (*names, *super().others())

    def toolsets(self, modes) -> set[str]:
        return set()

    def outside_paths(self) -> list[str]:
        reads, writes = self.places()
        return [part.strip() for path in (*writes, *reads) for part in path.split(";") if part]

    def places(self) -> tuple[list[str], list[str]]:
        """(paths it reads, folders it writes to), as they are written in the project."""
        reads, writes = [], []
        for group in self.root.children:
            if group.tag == "Import":
                reads.append(group.attributes.get("Project", ""))
            elif group.tag == "ItemGroup":
                for node in group.children:
                    if node.tag in (
                        "ProjectReference",
                        "Compile",
                        "None",
                        "Content",
                        "EmbeddedResource",
                    ):
                        reads.append(node.attributes.get("Include", ""))
                    reads += [part.text.strip() for part in node.children if part.tag == "HintPath"]
                    reads.append(node.attributes.get("HintPath", ""))
            elif group.tag == "Target":
                for node in group.children:
                    command = node.attributes.get("Command", "")
                    writes += [node.attributes.get(name, "") for name in _TARGETS]
                    writes += _PATHS.findall(command) if _COPIES.search(command) else []
            elif group.tag == "PropertyGroup":
                writes += [node.text.strip() for node in group.children if node.tag in _WRITTEN]
        return [path for path in reads if path], [path for path in writes if path]

    # changing

    def changed_for(
        self, setting: Setting, modes: tuple[Mode, ...], text: str | None
    ) -> SharpProject:
        """One value for every configuration is written once, without a condition."""
        if setting.place == PACKAGE:
            return self._with_package(setting.name, text)
        if len(modes) < len(self.modes):
            file = self
            for mode in modes:
                file = file.changed(setting, mode, text)
            return file
        data, nodes = self.data, []
        for group in self._property_groups():
            nodes += [(group, node) for node in group.children if node.tag == setting.name]
        plain = [
            node
            for group, node in nodes
            if not group.attributes.get("Condition") and not node.attributes.get("Condition")
        ]
        keep = plain[-1] if plain and text is not None else None
        for _, node in reversed(nodes):
            if node is keep:
                fresh = (
                    f"<{setting.name}>".encode() + self._xml(text) + f"</{setting.name}>".encode()
                )
                if node.text.strip() != text:
                    data = data[: node.start] + fresh + data[node.end :]
            elif _scope(node.attributes.get("Condition", "")) is not None:
                data = _without(data, node)
        file = self._again(data) if data != self.data else self
        if text is None or keep is not None:
            return file
        return file._with_plain(setting, text)

    def restored(self, setting: Setting, modes: tuple[Mode, ...], before: SharpProject):
        """The setting as another state of the file has it, without a trace of the change."""
        texts = {before.own_text(setting, mode) for mode in modes}
        if setting.place == PACKAGE or (len(modes) == len(self.modes) and len(texts) == 1):
            return self.changed_for(setting, modes, next(iter(texts)))
        file = self
        for mode in modes:
            cleared = file.changed(setting, mode, None)
            same = cleared.value(setting, mode) == before.value(setting, mode)
            file = cleared if same else file.changed(setting, mode, before.own_text(setting, mode))
        return file

    def _property_groups(self) -> list[Node]:
        groups = [group for group in self.root.children if group.tag == "PropertyGroup"]
        return [g for g in groups if _scope(g.attributes.get("Condition", "")) is not None]

    def _with_plain(self, setting: Setting, text: str) -> SharpProject:
        groups = [g for g in self._property_groups() if not g.attributes.get("Condition")]
        # a group with a label has a purpose of its own
        holder = next((g for g in groups if g.children and not g.attributes.get("Label")), None)
        if holder is not None:
            return self._inserted(holder, f"<{setting.name}>", self._xml(text), setting.name)
        return self._with_new_group(setting, text, "")

    def changed(self, setting: Setting, mode: Mode, text: str | None) -> SharpProject:
        """With another value for one configuration."""
        if setting.place == PACKAGE:
            return self._with_package(setting.name, text)
        nodes, holder = [], None
        for group in self._property_groups():
            scope = _scope(group.attributes.get("Condition", ""))
            mine = self._is_for(scope, mode)
            holder = group if mine and group.children else holder
            for node in group.children:
                own = _scope(node.attributes.get("Condition", ""))
                if node.tag != setting.name or own is None:
                    continue
                if mine or (scope == (None, None) and self._is_for(own, mode)):
                    nodes.append(node)
        if text is None:
            data = self.data
            for node in reversed(nodes):
                data = _without(data, node)
            return self if data == self.data else self._again(data)
        if nodes:
            node = nodes[-1]
            opening = self.data[node.start : node.inner]
            if opening.endswith(b"/>"):
                opening = opening[:-2].rstrip() + b">"
            if node.text.strip() == text:
                return self
            fresh = opening + self._xml(text) + f"</{setting.name}>".encode()
            return self._spliced(node.start, node.end, fresh)
        if holder is not None:
            result = self._inserted(holder, f"<{setting.name}>", self._xml(text), setting.name)
            if result.reads(setting, mode, text):
                return result
        return self._with_new_group(setting, text, self._condition(mode))

    def _is_for(self, scope, mode: Mode) -> bool:
        """Whether a condition means exactly this mode. With one platform nobody names it."""
        if scope is None or scope[0] is None or not _covers(scope, mode):
            return False
        return scope[1] is not None or len({m.platform for m in self.modes}) == 1

    def _condition(self, mode: Mode) -> str:
        if len({m.platform for m in self.modes}) == 1 and self.modern:
            return f"'$(Configuration)' == '{mode.configuration}'"
        return f"'$(Configuration)|$(Platform)' == '{mode.key}'"

    def _with_new_group(self, setting: Setting, text: str, condition: str) -> SharpProject:
        groups = [node for node in self.root.children if node.tag == "PropertyGroup"]
        at = groups[-1].end if groups else self.root.inner
        if self.root.outer == self.root.inner:
            raise ProjectError(f"{self.name} has no place for {setting.label}.")
        n, value = self.newline, self._xml(text).decode("utf-8")
        head = (
            f"<PropertyGroup Condition={quoteattr(condition)}>" if condition else "<PropertyGroup>"
        )
        block = (
            f"{n}{n}  {head}{n}    <{setting.name}>{value}</{setting.name}>{n}  </PropertyGroup>"
        )
        return self._spliced(at, at, block.encode("utf-8"))

    def _spliced(self, start: int, end: int, fresh: bytes) -> SharpProject:
        return self._again(self.data[:start] + fresh + self.data[end:])

    def _with_package(self, name: str, version: str | None) -> SharpProject:
        """Another version of a package, or the project without it."""
        for node in self._items(PACKAGE):
            if name not in (node.attributes.get("Include"), node.attributes.get("Update")):
                continue
            if version is None:
                return self._again(_without(self.data, node))
            child = next((part for part in node.children if part.tag == "Version"), None)
            if child is not None:
                fresh = f"<Version>{escape(version)}</Version>".encode()
                return self._spliced(child.start, child.end, fresh)
            opening = self.data[node.start : node.inner].decode("utf-8")
            key = "VersionOverride" if "VersionOverride" in node.attributes else "Version"
            if key in node.attributes:
                fresh = re.sub(
                    rf"(\b{key}\s*=\s*)(\"[^\"]*\"|'[^']*')",
                    lambda match: match[1] + quoteattr(version),
                    opening,
                )
            else:
                # the version stands in a file for all projects, and this one wants another
                end = re.search(r"\s*/?>$", opening)
                fresh = f"{opening[: end.start()]} VersionOverride={quoteattr(version)}{end[0]}"
            return self._spliced(node.start, node.inner, fresh.encode("utf-8"))
        return self if version is None else self._with_new_package(name, version)

    def _with_new_package(self, name: str, version: str) -> SharpProject:
        """One more package, beside the others or in a group of its own."""
        n, groups = self.newline, [g for g in self.root.children if g.tag == "ItemGroup"]
        item = f"<{PACKAGE} Include={quoteattr(name)} Version={quoteattr(version)} />"
        others = [node for g in groups for node in g.children if node.tag == PACKAGE]
        if others:
            at = others[-1].end
            line = self.data[: others[-1].start].rpartition(b"\n")[2]
            space = line.decode("utf-8") if not line.strip() else "    "
            return self._spliced(at, at, f"{n}{space}{item}".encode())
        if self.root.outer == self.root.inner:
            raise ProjectError(f"{self.name} has no place for {name}.")
        before = groups or [node for node in self.root.children if node.tag == "PropertyGroup"]
        at = before[-1].end if before else self.root.inner
        block = f"{n}{n}  <ItemGroup>{n}    {item}{n}  </ItemGroup>"
        return self._spliced(at, at, block.encode("utf-8"))


_WRITTEN = frozenset(
    "OutputPath OutDir BaseOutputPath IntermediateOutputPath BaseIntermediateOutputPath PublishDir "
    "PackageOutputPath ArtifactsPath DocumentationFile".split()
)


_TARGETS = ("DestinationFolder", "DestinationFiles")
# a command that copies something, and the paths in it
_COPIES = re.compile(r"(?i)\b(?:x?copy|robocopy|move|mklink|cp|mv)\b")
_PATHS = re.compile(r"[A-Za-z]:[\\/][^\"'<>|]*|\\\\[^\"'<>|]+|(?:\$\(\w+\))?\.\.[\\/][^\"'<>|\s]*")


def _listed(text: str) -> list[str]:
    return [part.strip() for part in text.split(";") if part.strip() and "$(" not in part]


def _version(node: Node) -> str:
    own = node.attributes.get("VersionOverride") or node.attributes.get("Version") or ""
    return own or next((part.text.strip() for part in node.children if part.tag == "Version"), "")


def _plain(file: ProjectFile, name: str) -> str:
    found = ""
    for group in file.root.children:
        if group.tag == "PropertyGroup" and not group.attributes.get("Condition"):
            for node in group.children:
                if node.tag == name and not node.attributes.get("Condition"):
                    found = node.text.strip()
    return found


def shared_by(path: Path) -> list[Path]:
    """What MSBuild reads beside a project: the closest file of each name, and not those above."""
    found = []
    for name in (SHARED, VERSIONS):
        for folder in path.parents:
            if (folder / name).is_file():
                found.append(folder / name)
                break
            if (folder / ".git").exists():
                # nothing above the repository belongs to it
                break
    return found


def _shared_files(path: Path):
    for file in shared_by(path):
        try:
            yield ProjectFile.read(file)
        except (ProjectError, OSError):
            continue
