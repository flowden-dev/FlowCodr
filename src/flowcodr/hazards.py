"""Finds code that is known to fill the memory of the Microsoft compiler.

A large table of objects with an initializer, or of objects with default values, is worked out
element by element while compiling, once in every file that includes it. A few such files at the
same time can take all memory of a computer. Nothing here compiles or runs code."""

from __future__ import annotations

import ast
import operator
import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import cancel
from .lookup import added_lines
from .symbols import CodeFile, family

# values the compiler writes one by one. Tables that filled 32 GB had 300,000 and more
MANY = 60_000
# without an initializer of its own only the default values of the members count
MANY_DEFAULTS = 250_000
MAX_TEXT = 1024 * 1024
MAX_CLASS = 40_000
SUFFIXES = (
    ".c",
    ".cc",
    ".cpp",
    ".cxx",
    ".h",
    ".hh",
    ".hpp",
    ".hxx",
    ".inl",
    ".ipp",
    ".tpp",
    ".ixx",
)
_PLAIN = re.compile(
    r"(?:const\s+|volatile\s+|unsigned\s+|signed\s+|std::|::)*"
    r"(?:bool|char(?:8|16|32)?_?t?|wchar_t|short|int|long|float|double|byte|BYTE|WORD|DWORD|BOOL"
    r"|u?int(?:_fast|_least)?(?:8|16|32|64)_t|size_t|ptrdiff_t|u?intptr_t)"
    r"(?:\s+(?:int|long|char|short|double))*"
)
_CONSTANT = re.compile(
    r"\b(?:constexpr|const|enum\b[^{;]*\{|,)[^=;{}()]*?\b([A-Za-z_]\w*)\s*(?:=|\{)\s*([^;,{}]{1,200}?)\s*[;,}]"
)
_CLASS = re.compile(
    r"\b(?:struct|class|union)\s+(?:alignas\([^)]*\)\s*)?([A-Za-z_]\w*)\b[^;{}()=]*\{"
)
_DEFINE = re.compile(r"(?m)^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)[ \t]+([^\n]{1,120}?)[ \t\r]*$")
_ENUM = re.compile(r"\benum\s+(?:class|struct)?\s*(\w+)[^{;]*\{([^{}]{1,4000})\}")
_PLAIN_ARRAY = re.compile(
    r"(?m)(?:^|[;{}:]|\b(?:static|inline|constexpr|constinit|const|thread_local))\s*"
    r"([A-Za-z_][\w:]*(?:<[^<>;]*>)?)\s+[A-Za-z_]\w*((?:\s*\[[^\[\]\n]+\])+)\s*(=?\s*\{\s*\{?\s*\}|;)"
)
_INCLUDE = re.compile(r'(?m)^[ \t]*#[ \t]*include[ \t]*"([^"\n]{1,200})"')
_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Div: operator.floordiv,
    ast.LShift: lambda a, b: a << min(b, 64),
    ast.RShift: lambda a, b: a >> min(b, 64),
    ast.BitOr: operator.or_,
}


@dataclass(frozen=True)
class Hazard:
    path: str
    line: int
    code: str
    count: int

    @property
    def text(self) -> str:
        return f"Table with {self.count:,} values that the compiler fills one by one"


class Constants:
    """Numbers behind names, as far as they are written out somewhere. Later texts only add
    names the earlier ones do not have."""

    def __init__(self, texts: Iterable[str], more: Constants | None = None):
        self._known: dict[str, str] = {}
        self._more = more
        for text in texts:
            for pattern in (_CONSTANT, _DEFINE):
                for name, value in pattern.findall(text):
                    self._known.setdefault(name, value)
            for name, body in _ENUM.findall(text):
                values = [v.strip() for v in body.split(",") if v.strip()]
                if values and "=" not in body:
                    self._known.setdefault(f"{name}.{values[-1]}", str(len(values) - 1))

    def _look_up(self, name: str) -> str | None:
        found = self._known.get(name)
        return found if found is not None or self._more is None else self._more._look_up(name)

    def value(self, text: str, depth: int = 0) -> int | None:
        text = re.sub(r"static_cast\s*<[^<>]*>", "", text)
        text = re.sub(r"\b(0[xX][0-9a-fA-F']+|\d[\d']*)[uUlLzZ]*\b", _digits, text)
        text = re.sub(r"\b(?:size_t|uint32_t|std)\b\s*(?:::)?", "", text).replace("::", ".").strip()
        if not text or len(text) > 200:
            return None
        try:
            return self._work_out(ast.parse(text, mode="eval").body, depth)
        except (SyntaxError, ValueError, ZeroDivisionError, RecursionError, MemoryError):
            return None

    def _work_out(self, node, depth: int) -> int | None:
        if isinstance(node, ast.Constant):
            return node.value if type(node.value) is int else None
        if isinstance(node, ast.Set) and len(node.elts) == 1:
            return self._work_out(node.elts[0], depth)
        if isinstance(node, ast.Name | ast.Attribute):
            name = node.id if isinstance(node, ast.Name) else node.attr
            owner = node.value if isinstance(node, ast.Attribute) else None
            scope = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")
            known = self._look_up(f"{scope}.{name}") or self._look_up(name)
            return self.value(known, depth + 1) if known and depth < 6 else None
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
            left, right = self._work_out(node.left, depth), self._work_out(node.right, depth)
            if left is None or right is None or max(abs(left), abs(right)) > 1 << 48:
                return None
            return _OPERATORS[type(node.op)](left, right)
        return None


def _digits(match) -> str:
    text = match[1].replace("'", "")
    return str(int(text, 16)) if text[:2].casefold() == "0x" else text.lstrip("0") or "0"


def _closing(text: str, start: int) -> int:
    """The place after the > that belongs to the < at `start`."""
    depth = 0
    # a shift such as 1 << 16 opens nothing
    text = text[: start + 2000].replace("<<", "..")
    for at in range(start, len(text)):
        if text[at] in "<(":
            depth += 1
        elif text[at] in ">)":
            depth -= 1
            if not depth:
                return at + 1
        elif text[at] in ";{}":
            break
    return -1


def _array(text: str, start: int, constants: Constants) -> tuple[str, int, int] | None:
    """(element, count, end) of the std::array whose < is at `start`, with nested ones."""
    end = _closing(text, start)
    if end < 0:
        return None
    inside = text[start + 1 : end - 1]
    depth, comma = 0, -1
    for at, sign in enumerate(inside.replace("<<", "..")):
        depth += (sign in "<(") - (sign in ">)")
        if sign == "," and not depth:
            comma = at
    if comma < 0:
        return None
    count = constants.value(inside[comma + 1 :])
    element = inside[:comma].strip()
    if count is None:
        return None
    nested = re.match(r"(?:std\s*::\s*)?array\s*<", element)
    if nested:
        inner = _array(element, nested.end() - 1, constants)
        if inner is None:
            return None
        return inner[0], count * inner[1], end
    return element, count, end


class Classes:
    """The members of classes, to know how many values an object has."""

    def __init__(self, constants: Constants):
        self.constants = constants
        self._places: dict[str, list[tuple[str, str, int]]] = {}

    def add(self, path: str, code: str):
        for match in _CLASS.finditer(code):
            self._places.setdefault(match[1], []).append((path, code, match.end()))

    def _body(self, element: str, near: str) -> str:
        *owners, name = re.split(r"\s*::\s*", element.split("<")[0].strip())
        places = self._places.get(name, [])
        if owners:
            # State of another class with the same name would give a wrong size
            owner = rf"\b(?:struct|class|namespace)\s+(?:\w+\s*::\s*)*{re.escape(owners[-1])}\b"
            places = [p for p in places if re.search(owner, p[1][: p[2]])]
        place = next((p for p in places if p[0] == near), places[0] if len(places) == 1 else None)
        if place is None:
            return ""
        _, code, start = place
        depth, body = 1, []
        for at in range(start, min(len(code), start + MAX_CLASS)):
            sign = code[at]
            if sign == "}":
                depth -= 1
                if not depth:
                    break
                if depth == 1:
                    body.append("}")
                continue
            if sign == "{":
                depth += 1
                if depth == 2:
                    body.append("{")
                continue
            if depth == 1:
                body.append(sign)
        text = "".join(body)
        # functions, nested classes and everything that needs no room in an object
        text = re.sub(r"\([^()]*\)[^;{}]*(?:\{\}|;)", ";", text)
        text = re.sub(r"\b(?:struct|class|enum|union)\b[^;{}]*\{\}", "", text)
        return re.sub(r"\b(?:static|using|friend|typedef)\b[^;]*;", ";", text)

    def look(self, element: str, near: str, depth: int = 0) -> tuple[int, bool]:
        """(values in one object, whether some of them have a default value)."""
        element = re.sub(r"\b(?:const|volatile|mutable|struct|class)\b", "", element).strip()
        table = re.match(r"(?:std\s*::\s*)?array\s*<", element)
        if table:
            found = _array(element, table.end() - 1, self.constants)
            if found is None:
                return 1, False
            inner, defaults = self.look(found[0], near, depth + 1)
            return found[1] * inner, defaults
        if depth > 5 or element.endswith("*") or _PLAIN.fullmatch(element):
            return 1, False
        if re.match(r"(?:std\s*::\s*)?atomic\b", element):
            return 1, True
        size, defaults = 0, False
        for row in self._body(element, near).split(";"):
            row = re.sub(r"^\s*(?:public|private|protected)\s*:", "", row).strip()
            member = re.match(
                r"((?:[\w:]+\s+)*?[\w:]+(?:<.*>)?[\s*&]+)([A-Za-z_].*)$", row, re.DOTALL
            )
            if not member:
                continue
            each, inside = self.look(member[1].strip(), near, depth + 1)
            for part in re.split(r",(?![^<{(\[]*[>})\]])", member[2]):
                count = 1
                for length in re.findall(r"\[([^\[\]]+)\]", part):
                    count *= self.constants.value(length) or 1
                size += each * count
                defaults = defaults or inside or "=" in part or "{" in part
        return max(size, 1), defaults


def find(path: str, text: str, constants: Constants | None = None, classes=None) -> list[Hazard]:
    """Tables in one file that cost the compiler a lot of memory."""
    if not path.casefold().endswith(SUFFIXES) or family(path) != "c" or len(text) > MAX_TEXT:
        return []
    if "array" not in text and "[" not in text:
        return []
    file = CodeFile(path, text)
    code, found = file.masked, {}
    constants = Constants([code], constants)
    if classes is None:
        classes = Classes(constants)
        classes.add(path, code)
    classes.constants = constants

    def check(at: int, element: str, count: int, filled: bool):
        element = re.sub(r"\s+", " ", element).strip()
        if count < 2 or _PLAIN.fullmatch(element) or element.endswith("*"):
            return
        size, defaults = classes.look(element, path)
        total = count * size
        if (filled and total >= MANY) or (defaults and total >= MANY_DEFAULTS):
            line = file.line_of(at)
            found.setdefault(line, Hazard(path, line, file.line_text(line).strip(), total))

    last = 0
    for match in re.finditer(r"\b(?:std\s*::\s*)?array\s*<", code):
        if match.start() < last:
            continue
        table = _array(code, match.end() - 1, constants)
        if table is None:
            continue
        element, count, last = table
        after = re.match(r"\s+[A-Za-z_]\w*\s*(=?\s*\{\s*\{?\s*\}|;)", code[last : last + 200])
        if after:
            check(match.start(), element, count, after[1] != ";")
    for match in _PLAIN_ARRAY.finditer(code):
        count = 1
        for size in re.findall(r"\[([^\[\]]+)\]", match[2]):
            count *= constants.value(size) or 0
        if match[1] not in ("return", "new", "delete", "case", "goto"):
            check(match.start(1), match[1], count, match[3] != ";")
    return [found[line] for line in sorted(found)]


def find_all(files: dict[str, str], only: dict[str, frozenset[int]] | None = None) -> list[Hazard]:
    """Tables in several files that know each other's constants and classes. `only` keeps
    certain lines."""
    texts = {
        path: text
        for path, text in files.items()
        if path.casefold().endswith(SUFFIXES) and len(text) <= MAX_TEXT
    }
    code = {path: CodeFile(path, text).masked for path, text in texts.items()}
    constants = Constants(code.values())
    classes = Classes(constants)
    for path, masked in code.items():
        classes.add(path, masked)
    hazards = [h for path, text in texts.items() for h in find(path, text, constants, classes)]
    if only is not None:
        hazards = [h for h in hazards if h.line in only.get(h.path, ())]
    return hazards


def in_patch(root: Path, before: dict[str, str], after: dict[str, str]) -> list[Hazard]:
    """Tables that a patch adds or changes. Files it includes are read for their constants."""
    files = {path: text for path, text in after.items() if path.casefold().endswith(SUFFIXES)}
    if not any("array" in text or "[" in text for text in files.values()):
        return []
    lines = {path: added_lines(before.get(path, ""), text) for path, text in files.items()}
    known, fresh = dict(files), list(files)
    for _ in range(2):
        wanted = []
        for path in fresh:
            for name in _INCLUDE.findall(known[path]):
                place = posixpath.normpath(posixpath.join(posixpath.dirname(path), name))
                if place not in known and not place.startswith(("..", "/")) and ":" not in place:
                    wanted.append(place)
        fresh = []
        for place in dict.fromkeys(wanted):
            cancel.check()
            try:
                file = root / place
                if file.stat().st_size <= MAX_TEXT:
                    known[place] = file.read_text(encoding="utf-8", errors="replace")
                    fresh.append(place)
            except (OSError, ValueError):
                continue
    return find_all(known, lines)
