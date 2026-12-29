"""Reads and changes the settings in C++ project files.

A change replaces only the bytes of the setting itself. Comments, order, line endings and
everything Visual Studio wrote stay as they are, so the result is a small, readable diff."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from xml.parsers import expat
from xml.sax.saxutils import escape, unescape

from .patch import PatchError
from .solution import Mode, platform_key

MAX_BYTES = 16 * 1024 * 1024


class ProjectError(PatchError):
    pass


@dataclass(frozen=True)
class Setting:
    """`place` is the group in the file: `Globals`, `Configuration`, `` for plain properties, or
    the name of a tool such as `ClCompile`."""

    name: str
    label: str
    place: str
    # text, list, lines, or choices as (value, label)
    kind: str = "text"
    choices: tuple[tuple[str, str], ...] = ()
    # what Visual Studio uses without the setting, as far as it is always the same
    usual: str = ""

    @property
    def key(self) -> str:
        return f"{self.place}/{self.name}"


def _yes(on: str = "Yes", off: str = "No") -> tuple[tuple[str, str], ...]:
    return (("true", on), ("false", off))


def _switch(name: str, label: str, place: str, usual: str = "") -> Setting:
    return Setting(name, label, place, "choice", _yes(), usual)


def _choice(name: str, label: str, place: str, choices: str, usual: str = "") -> Setting:
    """`choices` is `Value=Label` separated by `|`."""
    pairs = tuple(
        (value.strip(), (text or value).strip())
        for value, _, text in (c.partition("=") for c in choices.split("|"))
    )
    return Setting(name, label, place, "choice", pairs, usual)


C, L = "ClCompile", "Link"
CATALOG: tuple[tuple[str, str, tuple[Setting, ...]], ...] = (
    (
        "General",
        "sliders",
        (
            Setting("PlatformToolset", "Toolset", "Configuration", "toolset"),
            Setting("WindowsTargetPlatformVersion", "Windows SDK", "Globals"),
            _choice(
                "LanguageStandard",
                "C++ standard",
                C,
                "stdcpp14=C++14|stdcpp17=C++17|stdcpp20=C++20|stdcpp23preview=C++23 preview"
                "|stdcpplatest=Latest",
                "stdcpp14",
            ),
            _choice(
                "ConfigurationType",
                "Output",
                "Configuration",
                "Application=Program (.exe)|DynamicLibrary=Library (.dll)"
                "|StaticLibrary=Static library (.lib)|Utility|Makefile",
            ),
            Setting("TargetName", "Output name", ""),
            Setting("OutDir", "Output folder", ""),
            Setting("IntDir", "Temporary folder", ""),
            _choice(
                "CharacterSet",
                "Characters",
                "Configuration",
                "Unicode|MultiByte=Multi-byte|NotSet=Not set",
            ),
            _switch("WholeProgramOptimization", "Whole program optimization", "Configuration"),
            _switch("UseDebugLibraries", "Debug libraries", "Configuration"),
        ),
    ),
    (
        "Compiler",
        "code",
        (
            _choice(
                "Optimization",
                "Optimization",
                C,
                "Disabled=Off|MinSpace=Small code|MaxSpeed=Fast code|Full",
            ),
            Setting("PreprocessorDefinitions", "Defines", C, "list"),
            Setting("AdditionalIncludeDirectories", "Include folders", C, "list"),
            _choice(
                "WarningLevel",
                "Warnings",
                C,
                "TurnOffAllWarnings=Off|Level1=Level 1|Level2=Level 2|Level3=Level 3"
                "|Level4=Level 4|EnableAllWarnings=All",
                "Level1",
            ),
            _switch("TreatWarningAsError", "Warnings are errors", C, "false"),
            Setting("DisableSpecificWarnings", "Ignored warnings", C, "list"),
            _choice(
                "RuntimeLibrary",
                "Runtime",
                C,
                "MultiThreaded=Static (/MT)|MultiThreadedDLL=DLL (/MD)"
                "|MultiThreadedDebug=Static debug (/MTd)|MultiThreadedDebugDLL=DLL debug (/MDd)",
            ),
            _switch("MultiProcessorCompilation", "Several files at once", C, "false"),
            _switch("ConformanceMode", "Strict standard", C),
            _switch("SDLCheck", "SDL checks", C),
            _switch("BufferSecurityCheck", "Buffer checks", C, "true"),
            _choice(
                "ExceptionHandling",
                "Exceptions",
                C,
                "Sync=C++ (/EHsc)|SyncCThrow=C++ and C (/EHs)|Async=With SEH (/EHa)|false=Off",
                "Sync",
            ),
            _switch("RuntimeTypeInfo", "Type information", C, "true"),
            _choice(
                "InlineFunctionExpansion",
                "Inline",
                C,
                "Default|Disabled=Off|OnlyExplicitInline=Only inline|AnySuitable=Any suitable",
            ),
            _choice("FavorSizeOrSpeed", "Prefer", C, "Neither|Size=Small code|Speed=Fast code"),
            _switch("IntrinsicFunctions", "Intrinsic functions", C),
            _switch("FunctionLevelLinking", "Function level linking", C),
            _choice(
                "PrecompiledHeader",
                "Precompiled header",
                C,
                "NotUsing=Off|Use|Create",
                "NotUsing",
            ),
            Setting("PrecompiledHeaderFile", "Header file", C),
            _choice(
                "DebugInformationFormat",
                "Debug information",
                C,
                "None=Off|OldStyle=In the object files|ProgramDatabase=Program database"
                "|EditAndContinue=Edit and continue",
            ),
            _choice(
                "EnableEnhancedInstructionSet",
                "Instructions",
                C,
                "NotSet=Default|StreamingSIMDExtensions=SSE|StreamingSIMDExtensions2=SSE2"
                "|AdvancedVectorExtensions=AVX|AdvancedVectorExtensions2=AVX2"
                "|AdvancedVectorExtensions512=AVX-512|NoExtensions=None",
            ),
            _choice("FloatingPointModel", "Floating point", C, "Precise|Strict|Fast", "Precise"),
            _choice(
                "CallingConvention",
                "Calling convention",
                C,
                "Cdecl=__cdecl|FastCall=__fastcall|StdCall=__stdcall|VectorCall=__vectorcall",
                "Cdecl",
            ),
            _choice(
                "StructMemberAlignment",
                "Struct alignment",
                C,
                "Default|1Byte=1 byte|2Bytes=2 bytes|4Bytes=4 bytes|8Bytes=8 bytes"
                "|16Bytes=16 bytes",
                "Default",
            ),
            Setting("AdditionalOptions", "More options", C),
        ),
    ),
    (
        "Linker",
        "link",
        (
            Setting("AdditionalDependencies", "Libraries", L, "list"),
            Setting("AdditionalLibraryDirectories", "Library folders", L, "list"),
            _choice(
                "SubSystem",
                "Subsystem",
                L,
                "Console|Windows|NotSet=Not set|Native",
            ),
            _choice(
                "GenerateDebugInformation",
                "Debug information",
                L,
                "false=Off|true=On|DebugFastLink=Fast link|DebugFull=Full",
            ),
            _switch("GenerateMapFile", "Map file", L, "false"),
            _switch("LinkIncremental", "Incremental linking", ""),
            _switch("OptimizeReferences", "Drop unused code", L),
            _switch("EnableCOMDATFolding", "Merge equal functions", L),
            _choice(
                "LinkTimeCodeGeneration",
                "Link time optimization",
                L,
                "Default=Off|UseLinkTimeCodeGeneration=On"
                "|UseFastLinkTimeCodeGeneration=On, incremental",
            ),
            Setting("ModuleDefinitionFile", "Definition file", L),
            Setting("EntryPointSymbol", "Entry point", L),
            Setting("DelayLoadDLLs", "Delay loaded DLLs", L, "list"),
            Setting("ImportLibrary", "Import library", L),
            _switch("RandomizedBaseAddress", "Random base address", L, "true"),
            _switch("DataExecutionPrevention", "Data execution prevention", L, "true"),
            _switch("EnableUAC", "Manifest with UAC", L, "true"),
            Setting("AdditionalOptions", "More options", L),
        ),
    ),
    (
        "Events",
        "bolt",
        (
            Setting("Command", "Before build", "PreBuildEvent", "lines"),
            Setting("Command", "Before link", "PreLinkEvent", "lines"),
            Setting("Command", "After build", "PostBuildEvent", "lines"),
        ),
    ),
)
SETTINGS = {setting.key: setting for _, _, group in CATALOG for setting in group}


@dataclass
class Node:
    tag: str
    attributes: dict[str, str]
    # the element, and what is between its tags
    start: int
    inner: int = 0
    outer: int = 0
    end: int = 0
    text: str = ""
    children: list[Node] = field(default_factory=list)


@dataclass(frozen=True)
class Value:
    """`own` is set for exactly this mode, everything else comes from a group for several."""

    text: str
    own: bool


_BOTH = re.compile(
    r"\s*'\$\(Configuration\)\|\$\(Platform\)'\s*==\s*'([^'|]*)\|([^'|]*)'\s*", re.IGNORECASE
)
_ONE = re.compile(r"\s*'\$\((Configuration|Platform)\)'\s*==\s*'([^']*)'\s*", re.IGNORECASE)


def _scope(condition: str) -> tuple[str | None, str | None] | None:
    """(configuration, platform) of a condition, None for any. No result when it is about
    something else."""
    if not condition.strip():
        return None, None
    both = _BOTH.fullmatch(condition)
    if both:
        return both[1], both[2]
    one = _ONE.fullmatch(condition)
    if one:
        return (one[2], None) if one[1].casefold() == "configuration" else (None, one[2])
    return None


def _covers(scope: tuple[str | None, str | None] | None, mode: Mode) -> bool:
    if scope is None:
        return False
    configuration, platform = scope
    return (
        configuration is None or configuration.casefold() == mode.configuration.casefold()
    ) and (platform is None or platform_key(platform) == platform_key(mode.platform))


class ProjectFile:
    """The content of a project file. A change returns a new object and writes nothing."""

    def __init__(self, data: bytes, name: str = "project"):
        self.data, self.name = data, name
        self.root = self._parse()
        if self.root.tag != "Project":
            raise ProjectError(f"{name} is not a project file.")
        self.newline = "\r\n" if b"\r\n" in data else "\n"

    @classmethod
    def read(cls, path: Path) -> ProjectFile:
        try:
            if path.stat().st_size > MAX_BYTES:
                raise ProjectError(f"{path.name} is too large.")
            return cls(path.read_bytes(), path.name)
        except OSError as exc:
            raise ProjectError(f"{path.name} could not be read: {exc.strerror or exc}") from exc

    def _parse(self) -> Node:
        data = self.data
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            raise ProjectError(f"{self.name} is stored as UTF-16. Save it as UTF-8 first.")
        parser = expat.ParserCreate()
        parser.buffer_text = True
        top = Node("", {}, 0)
        stack = [top]

        def opened(tag, attributes):
            node = Node(tag, dict(attributes), parser.CurrentByteIndex)
            node.inner = _tag_end(data, node.start)
            stack[-1].children.append(node)
            stack.append(node)

        def closed(_):
            node = stack.pop()
            if data[node.inner - 2 : node.inner] == b"/>":
                node.outer = node.end = node.inner
            else:
                node.outer = parser.CurrentByteIndex
                node.end = data.index(b">", node.outer) + 1

        def characters(text):
            stack[-1].text += text

        parser.StartElementHandler = opened
        parser.EndElementHandler = closed
        parser.CharacterDataHandler = characters
        try:
            parser.Parse(data, True)
        except (expat.ExpatError, ValueError, UnicodeError) as exc:
            raise ProjectError(f"{self.name} is damaged: {exc}") from exc
        return top.children[0]

    # reading

    @property
    def modes(self) -> tuple[Mode, ...]:
        found = {}
        for group in self.root.children:
            for item in group.children if group.tag == "ItemGroup" else ():
                if item.tag == "ProjectConfiguration":
                    found[Mode.parse(item.attributes.get("Include", ""))] = None
        return tuple(m for m in found if m.configuration)

    def _groups(self, place: str):
        """(group, its scope) for every place where a setting may be."""
        tool = place not in ("", "Globals", "Configuration")
        for group in self.root.children:
            if group.tag != ("ItemDefinitionGroup" if tool else "PropertyGroup"):
                continue
            label = group.attributes.get("Label", "")
            if not tool and label != place:
                continue
            scope = _scope(group.attributes.get("Condition", ""))
            if not tool:
                yield group, group, scope
                continue
            for part in group.children:
                if part.tag == place:
                    yield group, part, _narrow(scope, part)

    def value(self, setting: Setting, mode: Mode) -> Value | None:
        """The last matching setting wins, as in the build itself."""
        found = None
        for _, holder, scope in self._groups(setting.place):
            for node in holder.children:
                inner = _narrow(scope, node)
                if node.tag == setting.name and _covers(inner, mode):
                    found = Value(node.text.strip(), None not in inner)
        return found

    def own_text(self, setting: Setting, mode: Mode) -> str | None:
        """What `changed` needs to bring this value back."""
        value = self.value(setting, mode)
        # the global properties have no conditions, so they always count as their own
        return value.text if value and (value.own or setting.place == "Globals") else None

    def toolsets(self, modes) -> set[str]:
        setting = SETTINGS["Configuration/PlatformToolset"]
        values = (self.value(setting, mode) for mode in modes)
        return {value.text for value in values if value and "$(" not in value.text}

    def sources(self) -> list[str]:
        """The C and C++ files the project compiles, as written in the project."""
        return [
            item.attributes["Include"]
            for group in self.root.children
            if group.tag == "ItemGroup"
            for item in group.children
            if item.tag == "ClCompile" and item.attributes.get("Include")
        ]

    def outside_paths(self) -> list[str]:
        """Every path in the project that is written out, for checks of where it leads."""
        found = []

        def visit(node: Node):
            for key in ("Include", "Project"):
                if node.attributes.get(key):
                    found.append(node.attributes[key])
            if not node.children and node.text.strip():
                found.extend(part.strip() for part in node.text.split(";"))
            for child in node.children:
                visit(child)

        visit(self.root)
        return [path for path in found if path]

    def detail(self, mode: Mode) -> int:
        """How much the project says about a mode. Unused ones only have what a wizard wrote."""
        size = 0
        for group in self.root.children:
            scope = _scope(group.attributes.get("Condition", ""))
            if scope is not None and scope != (None, None) and _covers(scope, mode):
                size += sum(1 + len(c.children) for c in group.children) * 40
                size += group.end - group.start
        return size

    # changing

    def changed(self, setting: Setting, mode: Mode, text: str | None) -> ProjectFile:
        """With another value for one mode, or without its own value when `text` is None."""
        if mode not in self.modes:
            mode = next(
                (m for m in self.modes if _covers((m.configuration, m.platform), mode)), mode
            )
        holder = nodes = None
        for _, part, scope in self._groups(setting.place):
            if scope is None:
                continue
            exact = None not in scope and _covers(scope, mode)
            shared = setting.place == "Globals" and scope == (None, None)
            if exact or shared:
                holder = part
            for node in part.children:
                inner = _narrow(scope, node)
                mine = inner is not None and None not in inner and _covers(inner, mode)
                if node.tag == setting.name and (mine or (shared and inner == (None, None))):
                    nodes = [*(nodes or []), node]
        if text is None:
            data = self.data
            for node in reversed(nodes or []):
                data = _without(data, node)
            return self if data == self.data else ProjectFile(data, self.name)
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
            return self._inserted(holder, f"<{setting.name}>", self._xml(text), setting.name)
        return self._with_group(setting, mode, text)

    def _xml(self, text: str) -> bytes:
        lines = text.replace("\r\n", "\n").split("\n")
        return self.newline.join(escape(line) for line in lines).encode("utf-8")

    def _spliced(self, start: int, end: int, fresh: bytes) -> ProjectFile:
        return ProjectFile(self.data[:start] + fresh + self.data[end:], self.name)

    def _indent(self, node: Node) -> str:
        line = self.data[self.data.rfind(b"\n", 0, node.start) + 1 : node.start]
        return line.decode("utf-8") if not line.strip() else ""

    def _inserted(self, holder: Node, opening: str, content: bytes, tag: str) -> ProjectFile:
        """A new element at the end of a group, on its own line."""
        outer = self._indent(holder)
        inner = self._indent(holder.children[0]) if holder.children else outer + "  "
        element = opening.encode() + content + f"</{tag}>".encode()
        line = self.newline.encode()
        if holder.outer == holder.inner == holder.end:
            head = self.data[holder.start : holder.inner][:-2].rstrip() + b">"
            closing = f"</{holder.tag}>".encode()
            fresh = head + line + inner.encode() + element + line + outer.encode() + closing
            return self._spliced(holder.start, holder.end, fresh)
        last = holder.children[-1].end if holder.children else holder.inner
        tail = b"" if self.data[last : holder.outer].strip(b" \t") else line + outer.encode()
        return self._spliced(last, last, line + inner.encode() + element + tail)

    def _with_group(self, setting: Setting, mode: Mode, text: str) -> ProjectFile:
        """The project has no group for this mode yet, so it gets one where Visual Studio would
        write it: next to the group of the same kind, or before the imports that need it."""
        tool = setting.place not in ("", "Globals", "Configuration")
        tag = "ItemDefinitionGroup" if tool else "PropertyGroup"
        for group in self.root.children:
            scope = _scope(group.attributes.get("Condition", ""))
            if tool and group.tag == tag and scope and None not in scope and _covers(scope, mode):
                inner = self._indent(group.children[0]) if group.children else "    "
                step = inner + "  "
                body = f"{self.newline}{step}<{setting.name}>".encode() + self._xml(text)
                body += f"</{setting.name}>{self.newline}{inner}".encode()
                return self._inserted(group, f"<{setting.place}>", body, setting.place)
        same = [
            g
            for g in self.root.children
            if g.tag == tag and (tool or g.attributes.get("Label", "") == setting.place)
        ]
        imports = [g for g in self.root.children if g.tag == "Import"]
        wanted = (
            "Microsoft.Cpp.props" if setting.place == "Configuration" else "Microsoft.Cpp.targets"
        )
        before = next(
            (i for i in imports if i.attributes.get("Project", "").endswith(wanted)), None
        )
        if same:
            at, lead = same[-1].end, self.newline + "  "
            tail = ""
        elif before is not None:
            at, lead, tail = before.start, "", self.newline + "  "
        else:
            raise ProjectError(f"{self.name} has no place for {setting.label}.")
        label = f' Label="{setting.place}"' if setting.place in ("Globals", "Configuration") else ""
        condition = f"'$(Configuration)|$(Platform)'=='{escape(mode.key)}'"
        n = self.newline
        value = self._xml(text).decode("utf-8")
        body = f"<{setting.name}>{value}</{setting.name}>"
        if tool:
            body = f"<{setting.place}>{n}      {body}{n}    </{setting.place}>"
        block = f'<{tag} Condition="{condition}"{label}>{n}    {body}{n}  </{tag}>'
        return self._spliced(at, at, (lead + block + tail).encode("utf-8"))


def _narrow(scope, node: Node):
    """The scope of an element inside a group. Its own condition can only narrow it."""
    own = _scope(node.attributes.get("Condition", ""))
    if scope is None or own is None:
        return None
    if own == (None, None):
        return scope
    if scope == (None, None):
        return own
    merged = tuple(a if b is None else b for a, b in zip(scope, own, strict=True))
    clash = any(a and b and a.casefold() != b.casefold() for a, b in zip(scope, own, strict=True))
    return None if clash else merged


def _tag_end(data: bytes, start: int) -> int:
    """The end of an opening tag. A > may be inside a quoted attribute."""
    quote = 0
    for at in range(start, len(data)):
        byte = data[at]
        if quote:
            quote = 0 if byte == quote else quote
        elif byte in b"\"'":
            quote = byte
        elif byte == 0x3E:
            return at + 1
    raise ProjectError("The project file ends inside a tag.")


def _without(data: bytes, node: Node) -> bytes:
    """Without an element and the line it leaves empty."""
    start, end = node.start, node.end
    line = data.rfind(b"\n", 0, start) + 1
    if not data[line:start].strip():
        follow = data.find(b"\n", end)
        if follow >= 0 and not data[end:follow].strip():
            return data[:line] + data[follow + 1 :]
    return data[:start] + data[end:]


def split_list(setting: Setting, text: str) -> tuple[list[str], bool]:
    """The entries of a list, and whether it adds the inherited ones."""
    inherited = f"%({setting.name})"
    parts = [part.strip() for part in text.split(";")]
    return [p for p in parts if p and p != inherited], inherited in parts


def join_list(setting: Setting, entries: list[str], inherit: bool) -> str:
    parts = [entry.strip() for entry in entries if entry.strip()]
    return ";".join([*parts, f"%({setting.name})"] if inherit else parts)


def plain(text: str) -> str:
    return unescape(text)
