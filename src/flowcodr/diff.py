"""Bounded, lazy side-by-side alignment and language-aware syntax spans."""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath

from pygments import lex
from pygments.lexers import TextLexer, get_lexer_by_name, get_lexer_for_filename
from pygments.util import ClassNotFound

from .engine import FileState
from .lines import ADDED, EQUAL, LOOK_NUMBERS, REMOVED, Colors, Line, Lines, Rows, Span
from .pictures import Pictures
from .theme import SyntaxStyle

MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_LINES = 20000
MAX_LINE_LENGTH = 10000
MAX_SYNTAX_BYTES = 512 * 1024
_UNUSUAL = re.compile(r"[^\n\t\x20-\x7e]")


@dataclass(frozen=True)
class Rendered:
    left: Sequence[Line]
    right: Sequence[Line]
    changes: tuple[int, ...]
    note: str
    limited: bool = False
    formatted: object = None
    # both sides as pictures, when the file is one
    picture: Pictures | None = None
    # classes and functions with their lines, before and after the patch
    outlines: tuple[tuple, tuple] = ((), ())
    # size, encoding and line endings before and after, and what is special about them
    facts: tuple[str, str] = ("", "")
    remark: str = ""


@dataclass(frozen=True)
class Part:
    """A changed piece of a file whose other lines are unknown."""

    old_start: int
    old: bytes
    new_start: int
    new: bytes


def _opcodes(old, new) -> list[tuple[str, int, int, int, int]]:
    """Like the ones of difflib. The equal beginning and end are found first, which is most of a
    file and what Git does too."""
    shared = min(len(old), len(new))
    start = 0
    while start < shared and old[start] == new[start]:
        start += 1
    end = 0
    while end < shared - start and old[-1 - end] == new[-1 - end]:
        end += 1
    a, b = len(old) - end, len(new) - end
    found = [("equal", 0, start, 0, start)] if start else []
    if start < a and start < b:
        matcher = difflib.SequenceMatcher(None, old[start:a], new[start:b], autojunk=True)
        found += [
            (tag, start + i, start + j, start + k, start + n)
            for tag, i, j, k, n in matcher.get_opcodes()
        ]
    elif start < a:
        found.append(("delete", start, a, start, b))
    elif start < b:
        found.append(("insert", start, a, start, b))
    if end:
        found.append(("equal", a, len(old), b, len(new)))
    return found


def line_changes(before: str, after: str) -> list[tuple[int, int, int, int]]:
    """Changed line ranges as (old start, old end, new start, new end), counted from 0."""
    return [
        (i, j, k, n)
        for tag, i, j, k, n in _opcodes(before.split("\n"), after.split("\n"))
        if tag != "equal"
    ]


def utf16_length(value: str) -> int:
    return len(value) if value.isascii() else len(value.encode("utf-16-le")) // 2


def character_index(text: str, position: int) -> int:
    """The index in a Python string for a position that Qt counts in UTF-16 units."""
    if text.isascii():
        return min(position, len(text))
    return len(text.encode("utf-16-le")[: position * 2].decode("utf-16-le", "ignore"))


def decode(content: bytes, encoding: str) -> tuple[str, str]:
    if encoding != "Auto":
        return content.decode(encoding, "replace"), encoding
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16", "replace"), "UTF-16"
    try:
        return content.decode("utf-8-sig"), "UTF-8"
    except UnicodeDecodeError:
        try:
            return content.decode("cp1252"), "Windows-1252 (auto fallback)"
        except UnicodeDecodeError:
            return content.decode("latin-1"), "Latin-1 (auto fallback)"


@lru_cache(maxsize=4096)
def _visible(char: str) -> str:
    hidden = unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp") or char == "\u00a0"
    return f"⟦U+{ord(char):04X}⟧" if hidden else char


def display_text(text: str) -> str:
    # Qt treats paragraph separators and NBSP specially; expose them without changing bytes
    return _UNUSUAL.sub(lambda match: _visible(match[0]), text)


def file_description(state: FileState, encoding: str, text: str | None = None) -> str:
    data = state.content
    if data is None:
        return "Absent"
    crlf = text.count("\r\n") if text is not None else data.count(b"\r\n")
    lf = (text.count("\n") if text is not None else data.count(b"\n")) - crlf
    endings = (
        "CRLF"
        if crlf and not lf
        else "LF"
        if lf and not crlf
        else "Mixed EOL"
        if crlf or lf
        else "No line breaks"
    )
    has_eol = text.endswith("\n") if text is not None else data.endswith(b"\n")
    eof = "" if not data or has_eol else " · no final newline"
    return f"{len(data):,} bytes · {encoding} · {endings}{eof}"


# files of Visual Studio that the lexers do not know by their name
_KINDS = {
    **dict.fromkeys((".vcxproj", ".csproj", ".props", ".targets", ".filters", ".slnx"), "xml"),
    **dict.fromkeys((".user", ".natvis", ".manifest", ".ruleset"), "xml"),
    **dict.fromkeys((".inl", ".ipp", ".tpp", ".ixx"), "cpp"),
}


def colors_of(text: str, filename: str) -> Colors:
    """The colors of a file."""
    kind = _KINDS.get(PurePosixPath(filename).suffix.casefold())
    if kind:
        return _colors(text, get_lexer_by_name(kind, stripnl=False, ensurenl=False))
    try:
        lexer = get_lexer_for_filename(filename, stripnl=False, ensurenl=False)
    except ClassNotFound:
        lexer = TextLexer(stripnl=False, ensurenl=False)
    return _colors(text, lexer)


def highlighted(text: str, filename: str) -> list[tuple[Span, ...]]:
    """Syntax spans for each line of a piece of code."""
    return colors_of(text, filename).rows()


def spans_for_language(text: str, language: str) -> list[tuple[Span, ...]]:
    try:
        lexer = get_lexer_by_name(language or "text", stripnl=False, ensurenl=False)
    except ClassNotFound:
        lexer = TextLexer(stripnl=False, ensurenl=False)
    return _colors(text, lexer).rows()


def _colors(text: str, lexer) -> Colors:
    count = text.count("\n") + 1
    none = Colors([], [0] * count)
    if len(text) > MAX_SYNTAX_BYTES:
        return none
    flat: list[int] = []
    ends: list[int] = []
    column = 0
    measure = len if text.isascii() else utf16_length
    numbers: dict = {}
    try:
        for token, value in lex(text, lexer):
            try:
                number = numbers[token]
            except KeyError:
                number = numbers[token] = _look_number(token)
            if "\n" in value:
                *parts, value = value.split("\n")
                for part in parts:
                    if part and number is not None:
                        flat += (column, measure(part), number)
                    ends.append(len(flat))
                    column = 0
            if value:
                length = measure(value)
                if number is not None:
                    flat += (column, length, number)
                column += length
    except Exception:
        return none
    # a lexer can add a line at the end
    ends.append(len(flat))
    del ends[count:]
    ends += [len(flat)] * (count - len(ends))
    del flat[ends[-1] :]
    return Colors(flat, ends)


def _look_number(token) -> int | None:
    look = _look(token)
    return LOOK_NUMBERS[look] if look else None


@lru_cache(maxsize=1024)
def _look(token) -> tuple[str, bool, bool] | None:
    """Color, bold and italic of a token type."""
    # lexers such as YAML emit token types the style does not list, so use the closest parent
    while not SyntaxStyle.styles_token(token) and token.parent is not None:
        token = token.parent
    spec = SyntaxStyle.style_for_token(token)
    return ("#" + spec["color"], spec["bold"], spec["italic"]) if spec["color"] else None


def _characters(
    old: str, new: str
) -> tuple[tuple[tuple[int, int], ...], tuple[tuple[int, int], ...]]:
    if max(len(old), len(new)) > 1200:
        return (), ()
    a, b = [], []
    for tag, i, j, k, n in difflib.SequenceMatcher(None, old, new, autojunk=True).get_opcodes():
        if tag != "equal":
            if i != j:
                a.append((utf16_length(old[:i]), utf16_length(old[i:j])))
            if k != n:
                b.append((utf16_length(new[:k]), utf16_length(new[k:n])))
    return tuple(a), tuple(b)


def render(before: FileState, after: FileState, filename: str, encoding: str = "Auto") -> Rendered:
    old, new = before.content or b"", after.content or b""
    is_binary = any(b"\0" in v and not v.startswith((b"\xff\xfe", b"\xfe\xff")) for v in (old, new))
    if is_binary or max(len(old), len(new)) > MAX_TEXT_BYTES:
        reason = (
            "Binary content"
            if is_binary
            else "Large file: code preview is limited to 2 MiB per side"
        )
        a = f"{file_description(before, 'raw bytes')}\nSHA-256: {before.digest or 'absent'}"
        b = f"{file_description(after, 'raw bytes')}\nSHA-256: {after.digest or 'absent'}"
        return Rendered(
            Lines.of(Line(s, None) for s in a.splitlines()),
            Lines.of(Line(s, None) for s in b.splitlines()),
            (),
            reason,
            True,
        )
    a, enc_a = decode(old, encoding)
    b, enc_b = decode(new, encoding)
    facts = file_description(before, enc_a, a), file_description(after, enc_b, b)
    note = f"Before: {facts[0]}   |   After: {facts[1]}"
    remarks = []
    forms = [fact.partition(" · ")[2] for fact in facts]
    if all(forms) and old and new and forms[0] != forms[1]:
        remarks.append(f"{forms[0]} → {forms[1]}")
    a, b = a.replace("\r\n", "\n"), b.replace("\r\n", "\n")
    shown_a, shown_b = display_text(a), display_text(b)
    if (shown_a, shown_b) != (a, b):
        remarks.append("Control/format characters shown as ⟦U+…⟧ labels")
    a, b = shown_a, shown_b
    left = a.removesuffix("\n").split("\n") if a else []
    right = b.removesuffix("\n").split("\n") if b else []
    if (
        len(left) > MAX_LINES
        or len(right) > MAX_LINES
        or any(len(s) > MAX_LINE_LENGTH for s in left + right)
    ):
        return Rendered(
            Lines.of([Line("Code preview exceeds the line/length limit.", None)]),
            Lines.of([Line("Use Patch source and file metadata to inspect this change.", None)]),
            (),
            " · ".join([note, *remarks]),
            True,
            facts=facts,
            remark=" · ".join(remarks),
        )
    colors_a, colors_b = colors_of(a, filename), colors_of(b, filename)
    rows_a, rows_b = Rows(colors_a), Rows(colors_b)
    starts = []
    for tag, i, j, k, n in _opcodes(left, right):
        if tag == "equal":
            rows_a.take(left, colors_a.ends, i, j, EQUAL)
            rows_b.take(right, colors_b.ends, k, n, EQUAL)
            continue
        first = len(rows_a.texts)
        starts.append(first)
        # the first lines of both sides belong together, the longer side goes on alone
        for offset in range(min(j - i, n - k)):
            x, y = _characters(left[i + offset], right[k + offset])
            if x:
                rows_a.emphasis[first + offset] = x
            if y:
                rows_b.emphasis[first + offset] = y
        rows_a.take(left, colors_a.ends, i, j, REMOVED)
        rows_b.take(right, colors_b.ends, k, n, ADDED)
        rows_a.fill(max(0, (n - k) - (j - i)))
        rows_b.fill(max(0, (j - i) - (n - k)))
    if old != new and not starts:
        remarks.append("Byte-level or line-ending change; see Patch source")
    if before.mode != after.mode:
        remarks.append(f"Mode {before.mode:o} → {after.mode:o}")
    if len(a) > MAX_SYNTAX_BYTES or len(b) > MAX_SYNTAX_BYTES:
        remarks.append("Syntax coloring limited above 512 KiB")
    return Rendered(
        rows_a.lines(),
        rows_b.lines(),
        tuple(starts),
        " · ".join([note, *remarks]),
        facts=facts,
        remark=" · ".join(remarks),
    )


def render_parts(parts: tuple[Part, ...], filename: str, encoding: str = "Auto") -> Rendered:
    """The changed pieces of a file below each other, with the line numbers of the file."""
    if not parts:
        line = Lines.of([Line("Content not in the patch", None)])
        return Rendered(line, line, (), "", True)
    if encoding == "Auto":
        # every piece alone could look like another encoding
        encoding = "utf-8"
        for part in parts:
            try:
                (part.old + part.new).decode("utf-8")
            except UnicodeDecodeError:
                encoding = "cp1252"
                break
    left: list[Line] = []
    right: list[Line] = []
    starts: list[int] = []
    remarks = ["Only the changed parts, the full file was not found"]
    for i, part in enumerate(parts):
        if i or max(part.old_start, part.new_start) > 1:
            left.append(Line("⋯", None, "gap"))
            right.append(Line("⋯", None, "gap"))
        shown = render(FileState("", part.old), FileState("", part.new), filename, encoding)
        starts += [len(left) + start for start in shown.changes]
        for rows, lines, first in (
            (left, shown.left, part.old_start),
            (right, shown.right, part.new_start),
        ):
            rows += [
                line._replace(number=line.number + first - 1) if line.number else line
                for line in lines
            ]
        if shown.remark and shown.remark not in remarks:
            remarks.append(shown.remark)
    remark = " · ".join(remarks)
    return Rendered(Lines.of(left), Lines.of(right), tuple(starts), remark, remark=remark)
