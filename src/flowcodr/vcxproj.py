"""Reads and changes the settings in C++ project files.

A change replaces only the bytes of the setting itself. Comments, order, line endings and
everything Visual Studio wrote stay as they are, so the result is a small, readable diff."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from xml.parsers import expat
from xml.sax.saxutils import escape

from .catalog import CATALOG, PROPERTIES, SETTINGS, Setting
from .patch import PatchError
from .solution import Mode, platform_key

MAX_BYTES = 16 * 1024 * 1024
# what a project is, and nothing anybody would want to set
_IDENTITY = {"ProjectGuid", "Keyword", "VCProjectVersion", "SccProjectName", "SccAuxPath"}
_IDENTITY |= {"SccLocalPath", "SccProvider", "ProjectTypeGuids"}


class ProjectError(PatchError):
    pass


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


def _all_scopes(outer, node: Node) -> list[tuple[str | None, str | None]]:
    """The scopes of an element inside of others. A condition may name several with Or."""
    parts = re.split(r"(?i)\s+or\s+", node.attributes.get("Condition", ""))
    own = [_scope(part) for part in parts]
    if None in own:
        return []
    return [found for a in outer for b in own if (found := _merged(a, b)) is not None]


def _covers(scope: tuple[str | None, str | None] | None, mode: Mode) -> bool:
    if scope is None:
        return False
    configuration, platform = scope
    return (
        configuration is None or configuration.casefold() == mode.configuration.casefold()
    ) and (platform is None or platform_key(platform) == platform_key(mode.platform))


class ProjectFile:
    """The content of a project file. A change returns a new object and writes nothing."""

    # what the page of the settings shows
    catalog, settings = CATALOG, SETTINGS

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
        """(what a setting may be in, its scope, whether Visual Studio would write it there)

        Properties count in every group, whatever its label says, so all of them are read."""
        tool = place not in PROPERTIES
        for group in self.root.children:
            if group.tag != ("ItemDefinitionGroup" if tool else "PropertyGroup"):
                continue
            scope = _scope(group.attributes.get("Condition", ""))
            if not tool:
                yield group, scope, group.attributes.get("Label", "") == place
                continue
            for part in group.children:
                if part.tag == place:
                    yield part, _narrow(scope, part), True

    def value(self, setting: Setting, mode: Mode) -> Value | None:
        """The last matching setting wins, as in the build itself."""
        place = "" if setting.place in PROPERTIES else setting.place
        for text, scope in reversed(self._index.get((place, setting.name), ())):
            if _covers(scope, mode):
                return Value(text, None not in scope)
        return None

    @cached_property
    def _index(self) -> dict[tuple[str, str], list[tuple[str, tuple]]]:
        """Every setting with its scope, by its place and name."""
        found: dict[tuple[str, str], list[tuple[str, tuple]]] = {}

        def note(holder: Node, scopes, place: str):
            for node in holder.children:
                for scope in _all_scopes(scopes, node):
                    found.setdefault((place, node.tag), []).append((node.text.strip(), scope))

        for group in self.root.children:
            scopes = _all_scopes([(None, None)], group)
            if group.tag == "PropertyGroup":
                note(group, scopes, "")
            elif group.tag == "ItemDefinitionGroup":
                for tool in group.children:
                    note(tool, _all_scopes(scopes, tool), tool.tag)
        return found

    def own_text(self, setting: Setting, mode: Mode) -> str | None:
        """What `changed` needs to bring this value back."""
        value = self.value(setting, mode)
        # the global properties have no conditions, so they always count as their own
        return value.text if value and (value.own or setting.place == "Globals") else None

    def others(self) -> tuple[Setting, ...]:
        """Settings the project has and the catalog does not know, so nothing stays hidden."""
        found: dict[str, Setting] = {}

        def note(name: str, place: str):
            known = (f"{p}/{name}" for p in (PROPERTIES if place in PROPERTIES else (place,)))
            if not any(key in self.settings for key in known) and name not in _IDENTITY:
                setting = Setting(name, name, place)
                found.setdefault(setting.key, setting)

        for group in self.root.children:
            if _scope(group.attributes.get("Condition", "")) is None:
                continue
            if group.tag == "PropertyGroup":
                place = group.attributes.get("Label", "")
                for node in group.children:
                    if not node.children:
                        note(node.tag, place if place in PROPERTIES else "")
            elif group.tag == "ItemDefinitionGroup":
                for tool in group.children:
                    for node in tool.children:
                        if not node.children:
                            note(node.tag, tool.tag)
        return tuple(found.values())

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

    def changed_for(
        self, setting: Setting, modes: tuple[Mode, ...], text: str | None
    ) -> ProjectFile:
        """The same value for several modes."""
        file = self
        for mode in modes:
            file = file.changed(setting, mode, text)
        return file

    def restored(self, setting: Setting, modes: tuple[Mode, ...], before: ProjectFile):
        """The setting as another state of the file has it."""
        file = self
        for mode in modes:
            file = file.changed(setting, mode, before.own_text(setting, mode))
        return file

    def changed(self, setting: Setting, mode: Mode, text: str | None) -> ProjectFile:
        """With another value for one mode, or without its own value when `text` is None."""
        if mode not in self.modes:
            mode = next(
                (m for m in self.modes if _covers((m.configuration, m.platform), mode)), mode
            )
        holder = nodes = None
        for part, scope, usual in self._groups(setting.place):
            if scope is None:
                continue
            exact = None not in scope and _covers(scope, mode)
            shared = setting.place == "Globals" and scope == (None, None)
            if usual and (exact or shared):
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
            result = self._spliced(node.start, node.end, fresh)
            if result.reads(setting, mode, text):
                return result
        if holder is not None:
            result = self._inserted(holder, f"<{setting.name}>", self._xml(text), setting.name)
            if result.reads(setting, mode, text):
                return result
        # a later group for several modes would win over that one
        result = self._with_group(setting, mode, text, last=bool(nodes or holder))
        if not result.reads(setting, mode, text):
            # some projects set the same before and after the import that reads it
            result = result._with_group(setting, mode, text, last=True, late=True)
        return result

    def reads(self, setting: Setting, mode: Mode, text: str) -> bool:
        value = self.value(setting, mode)
        return value is not None and value.text == text.strip()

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

    def _with_group(
        self, setting: Setting, mode: Mode, text: str, last: bool = False, late: bool = False
    ) -> ProjectFile:
        """The project has no group for this mode yet, so it gets one where Visual Studio would
        write it: next to the group of the same kind, or before the imports that need it."""
        tool = setting.place not in PROPERTIES
        tag = "ItemDefinitionGroup" if tool else "PropertyGroup"
        for group in self.root.children if not last else ():
            scope = _scope(group.attributes.get("Condition", ""))
            if tool and group.tag == tag and scope and None not in scope and _covers(scope, mode):
                inner = self._indent(group.children[0]) if group.children else "    "
                step = inner + "  "
                body = f"{self.newline}{step}<{setting.name}>".encode() + self._xml(text)
                body += f"</{setting.name}>{self.newline}{inner}".encode()
                return self._inserted(group, f"<{setting.place}>", body, setting.place)
        imports = [g for g in self.root.children if g.tag == "Import"]
        wanted = (
            "Microsoft.Cpp.props" if setting.place == "Configuration" else "Microsoft.Cpp.targets"
        )
        before = next(
            (i for i in imports if i.attributes.get("Project", "").endswith(wanted)), None
        )
        same = [
            g
            for g in self.root.children
            if g.tag == tag
            and (tool or last or late or g.attributes.get("Label", "") == setting.place)
            # the kind of the project has no effect after the import that reads it
            and (late or setting.place != "Configuration" or not before or g.end <= before.start)
        ]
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
    return None if scope is None or own is None else _merged(scope, own)


def _merged(outer, inner):
    """What two scopes have in common, or None."""
    pairs = list(zip(outer, inner, strict=True))
    if any(a and b and a.casefold() != b.casefold() for a, b in pairs):
        return None
    return tuple(a if b is None else b for a, b in pairs)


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
