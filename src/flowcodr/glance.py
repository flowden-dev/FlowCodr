"""What the card over a name shows: just enough of the code to understand it."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .symbols import CodeFile, Declaration, Scope

# neighbors above and below an enum value, and above and below a member or constant
NEAR_VALUE, NEAR_FIELD = 3, 2
MAX_ROWS = 10
# longer functions are for the inspector
MAX_BODY = 8
_QUALIFIED = (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl", ".ipp", ".tpp")
_NUMBER = re.compile(r"^[-+]?(?:0[xX][0-9a-fA-F']+|0[bB][01']+|\d[\d']*)[uUlLzZ]*$")
_SHIFT = re.compile(r"^\(?\s*(\d+)[uUlL]*\s*<<\s*(\d+)\s*\)?$")


@dataclass(frozen=True)
class Excerpt:
    """Lines of a file with their numbers. Lines without a value may be left out between them."""

    path: str
    rows: tuple[tuple[int, str], ...]
    # the line the card is about
    focus: int = 0
    added: frozenset[int] = frozenset()
    more: bool = False


@dataclass(frozen=True)
class Glance:
    """`headline` is the declaration with its class and value, `was` the same before the patch."""

    best: Declaration
    headline: str
    was: str = ""
    # the body or the header line, whichever `best` is not
    other: Declaration | None = None
    more: int = 0
    excerpt: Excerpt | None = None


def glance(workspace, found) -> Glance | None:
    """Looks up the rest for an answer of `Workspace.describe`."""
    if not found.declarations:
        return None
    best = found.declarations[0]
    file = workspace.file(best.path, not best.removed)
    if file is None:
        return Glance(best, best.signature, more=len(found.declarations) - 1)
    other = _counterpart(best, found.declarations)
    line = headline(file, best)
    return Glance(
        best,
        line,
        _before(workspace, best, line),
        other,
        len(found.declarations) - 1 - bool(other),
        _excerpt(workspace, file, best, other),
    )


def _counterpart(best: Declaration, declarations) -> Declaration | None:
    """The body of a function that was found in its header, or the other way round."""
    if best.kind != "function" or best.local:
        return None
    same = [
        d
        for d in declarations
        if d is not best
        and (d.kind, d.container) == (best.kind, best.container)
        and d.definition != best.definition
        and _parameters(d.signature) == _parameters(best.signature)
    ]
    return same[0] if len(same) == 1 else None


def _parameters(signature: str) -> int:
    """How many parameters a function has. Names and defaults may differ between files."""
    inside = signature[signature.find("(") + 1 : signature.rfind(")")]
    inside = re.sub(r"<[^<>]*>|\([^()]*\)", "", inside).strip()
    return 0 if inside in ("", "void") else inside.count(",") + 1


# the line at the top


def headline(file: CodeFile, d: Declaration) -> str:
    """The declaration as one would write it from outside: with its class and its value."""
    text = d.signature
    if d.container and file.suffix in _QUALIFIED and d.kind in ("value", "field", "function"):
        name = re.compile(rf"(?<![\w:~])~?{re.escape(d.name)}\b")
        text = name.sub(lambda m: f"{d.container}::{m[0]}", text, count=1)
    if d.kind == "value" and "=" not in d.signature:
        number = enum_value(file, d)
        if number is not None:
            text += f" = {number}"
    return text


def enum_value(file: CodeFile, d: Declaration) -> int | None:
    """The number of an enum value that has none written down, or None if it is not certain."""
    scope = _scope_of(file, d, "enum")
    if scope is None or file.suffix in (".rs", ".swift", ".java", ".kt"):
        return None
    text = file.masked[scope.body : scope.end - 1].lstrip()
    if "#" in text or re.search(r"\w\s*\(", text):
        return None
    known: dict[str, int] = {}
    last: int | None = -1
    for part in text.lstrip("{").split(","):
        name, equals, value = part.partition("=")
        name = name.strip().split("[")[0].strip()
        if equals:
            last = _number(value.strip(), known)
        elif last is not None:
            last += 1
        if last is not None:
            known[name] = last
        if name == d.name:
            return last
    return None


def _number(text: str, known: dict[str, int]) -> int | None:
    if text in known:
        return known[text]
    if _NUMBER.match(text):
        plain = re.sub(r"[uUlLzZ]+$", "", text.replace("'", ""))
        octal = re.fullmatch(r"[-+]?0\d+", plain)
        return int(plain, 8 if octal else 0)
    shift = _SHIFT.match(text)
    return int(shift[1]) << int(shift[2]) if shift and int(shift[2]) < 64 else None


def _before(workspace, best: Declaration, line: str) -> str:
    """The declaration before the patch, if the patch changes what it says. This also finds
    enum values that only move because of a new one above them."""
    if best.local or best.removed or best.path not in workspace.before:
        return ""
    old, new = workspace.file(best.path, False), workspace.file(best.path)
    if old is None or new is None:
        return ""

    def same(file: CodeFile) -> list[Declaration]:
        key = best.kind, best.container
        return [d for d in file.declarations(best.name) if (d.kind, d.container) == key]

    earlier, now = same(old), same(new)
    lines = [headline(old, d) for d in earlier]
    if len(earlier) != len(now) or line in lines:
        return ""
    if len(earlier) == 1:
        return lines[0]
    # overloads: the one that has no partner any more, if there is only one
    kept = {headline(new, d) for d in now}
    gone = [text for text in lines if text not in kept]
    return gone[0] if len(gone) == 1 else ""


# the lines below


def _scope_of(file: CodeFile, d: Declaration, *kinds: str) -> Scope | None:
    around = [s for s in file.around(d.at) if s.kind in kinds]
    return around[-1] if around else None


def _excerpt(workspace, file: CodeFile, best: Declaration, other) -> Excerpt | None:
    if best.local:
        return None
    if best.kind == "function":
        body = best if best.definition else other
        if body is None:
            return None
        if body is not best:
            file = workspace.file(body.path, not body.removed)
        rows, focus, more = _body(file, body) if file else (), 0, False
    elif best.kind == "value":
        rows, focus, more = _near(file, best, NEAR_VALUE), best.line, False
    elif best.kind in ("class", "enum") and best.definition:
        rows, more = _members(file, best)
        focus = 0
    elif best.kind in ("field", "variable", "macro"):
        rows, focus, more = _near(file, best, NEAR_FIELD), best.line, False
    else:
        return None
    if not rows or (focus and len(rows) < 2):
        return None
    path = file.path
    added = frozenset() if best.removed else workspace.added(path)
    return Excerpt(path, _dedent(rows), focus, added & {n for n, _ in rows}, more)


def _dedent(rows) -> tuple[tuple[int, str], ...]:
    lines = [(number, text.expandtabs(4).rstrip()) for number, text in rows]
    margin = min(len(text) - len(text.lstrip()) for _, text in lines if text)
    return tuple((number, text[margin:]) for number, text in lines)


def _near(file: CodeFile, d: Declaration, reach: int):
    """The lines around a declaration up to the next blank line or the end of its block."""
    first, last = 1, len(file.starts)
    scope = _scope_of(file, d, "enum", "class", "namespace", "function")
    if scope is not None:
        first = file.line_of(scope.body) + 1
        last = scope.last - 1 if scope.last > scope.line else scope.last
    rows = [(d.line, file.line_text(d.line))]
    for step in (-1, 1):
        line = d.line + step
        while first <= line <= last and abs(line - d.line) <= reach:
            text = file.line_text(line)
            if not text.strip() or not _belongs(file, line, d.kind):
                break
            rows.insert(0 if step < 0 else len(rows), (line, text))
            line += step
    return tuple(rows)


def _belongs(file: CodeFile, line: int, kind: str) -> bool:
    """Whether a line next to a declaration is one of the same sort."""
    code = _code(file, line)
    if kind == "value":
        return True
    if kind == "macro":
        return bool(re.match(r"#\s*define\b", code))
    if file.family == "python":
        return bool(re.match(r"[\w.]+\s*(?::[^=]+)?=|\w+\s*:\s*\w", code))
    if re.match(r"using\b|typedef\b|friend\b|return\b|#", code):
        return False
    return not code or code.endswith(";") and "(" not in code


def _code(file: CodeFile, line: int) -> str:
    """A line without its comments."""
    begin = file.offset(line)
    return file.code[begin : begin + len(file.line_text(line))].strip()


def _members(file: CodeFile, d: Declaration):
    """The first members of a class or an enum, without the bodies of its functions."""
    scope = next((s for s in file.scopes if s.at == d.at), None)
    if scope is None:
        return (), False
    inner = [s for s in file.scopes if scope.body <= s.start and s.end <= scope.end and s != scope]
    hidden = {
        line for s in inner for line in range(file.line_of(s.body) + 1, max(s.last, s.line) + 1)
    }
    if file.family != "python" and scope.last == scope.line:
        return (((scope.line, file.line_text(scope.line)),), False)
    first = file.line_of(scope.body) + (file.family != "python")
    last = scope.last - (file.family != "python")
    docs = _docstring_lines(file, scope)
    rows = []
    for line in range(first, last + 1):
        if line in hidden or line in docs or line == scope.line:
            continue
        code = _code(file, line)
        if not code or not re.search(r"\w", code):
            continue
        if re.fullmatch(r"(?:public|private|protected|signals|Q_SIGNALS)\b[^:]*:|[A-Z_]+", code):
            continue
        if len(rows) == MAX_ROWS:
            return tuple(rows), True
        rows.append((line, file.line_text(line)))
    return tuple(rows), False


def _body(file: CodeFile, d: Declaration):
    """All lines of a short function."""
    scope = next((s for s in file.scopes if s.at == d.at), None)
    if scope is None:
        return ()
    if scope.last == scope.line:
        return ((scope.line, file.line_text(scope.line)),)
    python = file.family == "python"
    docs = _docstring_lines(file, scope)
    first = file.line_of(scope.body) + (not python or file.line_of(scope.body) == scope.line)
    rows = [
        (line, file.line_text(line))
        for line in range(first, scope.last + python)
        if line not in docs and line != scope.line
    ]
    while rows and not rows[0][1].strip():
        rows.pop(0)
    while rows and not rows[-1][1].strip():
        rows.pop()
    return tuple(rows) if len(rows) <= MAX_BODY else ()


def _docstring_lines(file: CodeFile, scope: Scope) -> frozenset[int]:
    if file.family != "python":
        return frozenset()
    found = re.compile(r"\s*[rRuU]?(\"\"\".*?\"\"\"|'''.*?'''|\"[^\"\n]*\"|'[^'\n]*')", re.S).match(
        file.code, scope.body
    )
    if not found:
        return frozenset()
    return frozenset(range(file.line_of(found.start(1)), file.line_of(found.end(1) - 1) + 1))
