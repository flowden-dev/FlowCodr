"""The rules of the user for code, which the review points out. No Qt here.

A rule is a text or an expression, the kind of files it is for and the part of the code it looks
at, such as only comments. That is enough for most habits and stays quick to write down."""

from __future__ import annotations

import re
import re._parser as _parser
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, replace
from functools import cached_property, lru_cache

from .changed import Changed
from .symbols import CodeFile, _blank
from .triage import fits, patterns

ANYWHERE, CODE, COMMENTS, STRINGS, LOCALS = "anywhere", "code", "comments", "strings", "locals"
WHERE = (
    (ANYWHERE, "Anywhere"),
    (CODE, "Code"),
    (COMMENTS, "Comments"),
    (STRINGS, "Strings"),
    (LOCALS, "Inside functions"),
)
TEXT, EXPRESSION = "text", "expression"
KINDS = ((TEXT, "Text"), (EXPRESSION, "Regular expression"))
ERROR, WARNING, HINT = "error", "warning", "hint"
LEVELS = ((ERROR, "Error"), (WARNING, "Warning"), (HINT, "Hint"))
TONES = {ERROR: "error", WARNING: "warn", HINT: "signal"}
EVERYWHERE = "all"
PROJECT, REPOSITORY = "project:", "repository:"
CPP = "*.c; *.cc; *.cpp; *.cxx; *.h; *.hh; *.hpp; *.hxx; *.inl; *.ipp; *.ixx"
CSHARP = "*.cs"
PYTHON = "*.py; *.pyw"
SOURCE = f"{CPP}; {CSHARP}; {PYTHON}; *.js; *.ts; *.au3"
# findings of one rule in one file, and lines that are too long to search
MOST, LONGEST = 200, 4000


_REPEATS = (_parser.MAX_REPEAT, _parser.MIN_REPEAT)


def _may_vary(item) -> bool:
    """A part that fits texts of different lengths, or nothing at all."""
    kind, value = item
    if kind in _REPEATS:
        return value[0] != value[1]
    if kind is _parser.SUBPATTERN:
        return all(map(_may_vary, value[3]))
    if kind is _parser.BRANCH:
        return any(all(map(_may_vary, way)) for way in value[1])
    return kind in (_parser.AT, _parser.ASSERT, _parser.ASSERT_NOT)


def _endless(items, more: bool) -> bool:
    """Whether a repeated part holds nothing but repeated parts, with something behind it. There
    are too many ways to divide a text among them, and all are tried when the end does not fit."""
    items = list(items)
    for at, (kind, value) in enumerate(items):
        behind = more or at + 1 < len(items)
        if kind in _REPEATS:
            low, high, inside = value
            inner = list(inside)
            loops = any(k in _REPEATS and v[1] > 50 for k, v in _flat(inner))
            if high > 10 and behind and loops and all(map(_may_vary, inner)):
                return True
            if _endless(inner, behind or high > 1):
                return True
        elif kind is _parser.SUBPATTERN and _endless(value[3], behind):
            return True
        elif kind is _parser.BRANCH and any(_endless(way, behind) for way in value[1]):
            return True
        elif kind in (_parser.ASSERT, _parser.ASSERT_NOT) and _endless(value[1], True):
            return True
    return False


def _flat(items):
    for kind, value in items:
        yield kind, value
        if kind is _parser.SUBPATTERN:
            yield from _flat(value[3])
        elif kind is _parser.BRANCH:
            for way in value[1]:
                yield from _flat(way)


@lru_cache(maxsize=512)
def trouble(expression: str) -> str:
    """Why an expression cannot be used, in words for the user."""
    try:
        # the parser of Python itself, so both read it the same way
        parts = _parser.parse(expression)
        re.compile(expression)
    except (re.error, RecursionError, OverflowError) as exc:
        return str(exc)[:1].upper() + str(exc)[1:]
    return "Can take forever" if _endless(parts, False) else ""


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: str
    files: str = CPP
    where: str = CODE
    kind: str = EXPRESSION
    case: bool = True
    level: str = WARNING
    # a line that fits this is fine
    unless: str = ""
    # what to do instead, for the tooltip and for the annotation
    advice: str = ""
    # only lines of the patch, or everything in a file that it changes
    new_only: bool = True
    on: bool = True
    scope: str = EVERYWHERE

    @classmethod
    def load(cls, data) -> Rule | None:
        """A saved rule. Nothing when it has no name or no pattern."""
        if not isinstance(data, dict):
            return None
        usual, values = cls("", ""), {}
        for name in ("name", "pattern", "files", "unless", "advice", "scope"):
            values[name] = data[name] if isinstance(data.get(name), str) else getattr(usual, name)
        for name in ("case", "new_only", "on"):
            values[name] = data[name] if isinstance(data.get(name), bool) else getattr(usual, name)
        for name, known in (("where", WHERE), ("kind", KINDS), ("level", LEVELS)):
            values[name] = (
                data[name] if data.get(name) in [key for key, _ in known] else getattr(usual, name)
            )
        rule = cls(**values)
        return rule if rule.name.strip() and rule.pattern else None

    def dump(self) -> dict:
        return asdict(self)

    def problem(self) -> str:
        """Why the rule cannot be used, in words for the user."""
        for text in (self.pattern if self.kind == EXPRESSION else "", self.unless):
            if found := trouble(text):
                return found
        if not self.pattern:
            return "Empty pattern"
        if self.kind == EXPRESSION and re.compile(self.pattern).match(""):
            return "Fits every line"
        return ""


# ready to use. The first ones are on from the beginning
PRESETS = (
    Rule(
        "Semicolon in comment",
        r"[A-Za-z]{2,}[\"')]?;\s+(?=[A-Za-z])",
        where=COMMENTS,
        unless=r"[={}]|^\W*(?:return|break|int|void|auto|bool|char|const|delete|unsigned)\b",
        advice="Use a comma, the word so, or a new line",
    ),
    Rule(
        "Pointless const",
        r"(?<![\w*&(,<])(?:static\s+)?const\s+(?:unsigned\s+|signed\s+)?(?:bool|char|short|int|long(?:\s+long)?|float"
        r"|double|size_t|u?int(?:8|16|32|64)_t|u?intptr_t|BYTE|WORD|DWORD|DWORD64|BOOL|INT|UINT|LONG|ULONG)"
        r"\s+\w+\s*(?:=(?!=)|\{|\()",
        where=LOCALS,
        unless=r"\bconstexpr\b",
        advice="A local copy of a simple type needs no const",
    ),
    Rule("Open task", r"\b(?:TODO|FIXME|HACK|XXX)\b", SOURCE, COMMENTS, level=HINT, on=False),
    Rule(
        "Debug output",
        r"\b(?:printf|OutputDebugString[AW]?|Debug\.Write(?:Line)?|Console\.Write(?:Line)?|ConsoleWrite|console\.log)"
        r"\s*\(|\bstd::c(?:out|err)\b|^\s*print\s*\(",
        SOURCE,
        advice="Remove it or use the log",
        on=False,
    ),
    Rule(
        "Using namespace in header",
        r"^\s*using\s+namespace\b",
        "*.h; *.hh; *.hpp; *.hxx",
        level=ERROR,
        on=False,
    ),
    Rule("NULL instead of nullptr", r"\bNULL\b", CPP, advice="Use nullptr", on=False),
    Rule(
        "C cast",
        r"\(\s*(?:unsigned\s+)?(?:char|short|int|long|float|double|BYTE|WORD|DWORD|size_t)\s*\**\s*\)\s*[\w(&*]",
        CPP,
        unless=r"\bsizeof\b",
        advice="Use static_cast",
        on=False,
    ),
    Rule("Bare except", r"^\s*except\s*:|catch\s*\(\s*\.\.\.\s*\)", SOURCE, level=ERROR, on=False),
    Rule(
        "Async void",
        r"\basync\s+void\b",
        CSHARP,
        unless=r"EventArgs|override",
        advice="Return Task, so errors are seen",
        on=False,
    ),
    Rule(
        "Blocking wait", r"\.(?:Result\b(?!\s*\()|Wait\(\))", CSHARP, advice="Use await", on=False
    ),
    Rule("Long line", r"^.{121,}$", SOURCE, ANYWHERE, level=HINT, on=False),
    Rule("Trailing spaces", r"[ \t]+$", "*", ANYWHERE, unless=r"^\s*$", level=HINT, on=False),
    Rule("Tab in indentation", r"^ *\t", SOURCE, ANYWHERE, level=HINT, on=False),
    Rule("Dash in text", "\N{EN DASH}|\N{EM DASH}", "*.md; *.txt; *.rst", ANYWHERE, on=False),
)


def standard() -> tuple[Rule, ...]:
    return tuple(rule for rule in PRESETS if rule.on)


def load(saved) -> tuple[Rule, ...]:
    """The rules of the user, or the usual ones before anything was changed."""
    if not isinstance(saved, list):
        return standard()
    return tuple(rule for row in saved if (rule := Rule.load(row)) is not None)


def for_repository(rules: Iterable[Rule], root: str, projects: Iterable[int]) -> tuple[Rule, ...]:
    """The rules that are on and meant for this repository."""
    from .storage import path_key

    numbers = {str(number) for number in projects}
    found = []
    for rule in rules:
        if not rule.on or rule.problem():
            continue
        if rule.scope.startswith(PROJECT) and rule.scope.removeprefix(PROJECT) not in numbers:
            continue
        if rule.scope.startswith(REPOSITORY):
            if not root or path_key(rule.scope.removeprefix(REPOSITORY)) != path_key(root):
                continue
        found.append(rule)
    return tuple(found)


@dataclass(frozen=True)
class Finding:
    rule: str
    level: str
    line: int
    # the characters it is about
    start: int
    length: int
    text: str
    advice: str = ""

    @property
    def words(self) -> str:
        return f"{self.rule}: {self.advice}" if self.advice else self.rule


@lru_cache(maxsize=256)
def _compiled(rule: Rule) -> tuple[re.Pattern, re.Pattern | None]:
    flags = 0 if rule.case else re.IGNORECASE
    pattern = rule.pattern if rule.kind == EXPRESSION else re.escape(rule.pattern)
    return re.compile(pattern, flags), re.compile(rule.unless, flags) if rule.unless else None


class Parts:
    """The lines of one file, each time with only the part that a rule looks at. Everything else is
    blank, so a place in it is the same place in the file."""

    def __init__(self, changed: Changed):
        self._changed = changed
        self._file: CodeFile | None = changed.code(True)
        self._made: dict[str, list[str] | None] = {}

    @cached_property
    def numbers(self) -> list[int]:
        return [number for number, _ in self._changed.added]

    def lines(self, where: str, new_only: bool) -> list[tuple[int, str]]:
        if self._file is None:
            # no code, or only the patch is known. Everything in it is text
            return list(self._changed.added) if where in (ANYWHERE, CODE) else []
        if where not in self._made:
            self._made[where] = self._part(where).split("\n")
        found = self._made[where]
        if not new_only:
            return list(enumerate(found, 1))
        return [(n, found[n - 1]) for n in self.numbers if n <= len(found)]

    def _part(self, where: str) -> str:
        file = self._file
        if where == ANYWHERE:
            return file.text
        if where == CODE:
            return file.masked
        if where == COMMENTS:
            return _only_where_different(file.text, file.code)
        if where == STRINGS:
            return _only_where_different(file.code, file.masked)
        kept, last = [], 0
        for scope in file.scopes:
            if scope.kind == "function" and scope.end > last:
                begin = max(scope.body, last)
                kept += [_blank(file.masked[last:begin]), file.masked[begin : scope.end]]
                last = scope.end
        kept.append(_blank(file.masked[last:]))
        return "".join(kept)

    def source(self, number: int) -> str:
        if self._file is not None:
            return self._file.line_text(number)
        return dict(self._changed.added).get(number, "")


def _only_where_different(full: str, without: str) -> str:
    """The characters that are missing in the other text, which has the same length."""
    if full == without:
        return _blank(full)
    parts = []
    for a, b in zip(full.split("\n"), without.split("\n"), strict=True):
        if a == b:
            parts.append(" " * len(a))
            continue
        # what is beside the comment stays blank
        begin = next(i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y)
        end = next(i for i in range(len(a), 0, -1) if a[i - 1] != b[i - 1])
        kept = "".join(
            x if x != y or x == " " else " "
            for x, y in zip(a[begin:end], b[begin:end], strict=True)
        )
        parts.append(" " * begin + kept + " " * (len(a) - end))
    return "\n".join(parts)


def check(changed: Changed, rules: Iterable[Rule], parts: Parts | None = None) -> list[Finding]:
    """What breaks a rule in one file, from top to bottom."""
    if changed.new is None or changed.binary:
        return []
    parts, found = parts or Parts(changed), []
    for rule in rules:
        if not fits(changed.path, patterns(rule.files) or ["*"]):
            continue
        pattern, unless = _compiled(rule)
        count = 0
        for number, text in parts.lines(rule.where, rule.new_only):
            if len(text) > LONGEST or not (match := pattern.search(text)):
                continue
            if unless is not None and unless.search(text):
                continue
            begin, end = match.span()
            if text[begin:end].strip():
                end -= len(text[begin:end]) - len(text[begin:end].rstrip())
                begin += len(text[begin:end]) - len(text[begin:end].lstrip())
            found.append(
                Finding(
                    rule.name,
                    rule.level,
                    number,
                    begin,
                    max(1, end - begin),
                    parts.source(number).strip()[:300],
                    rule.advice,
                )
            )
            count += 1
            if count >= MOST:
                break
    found.sort(key=lambda finding: (finding.line, finding.start))
    return found


def tried(rule: Rule, sample: str) -> list[Finding]:
    """What a rule finds in an example, whatever kind of files it is for."""
    name = next((p for p in patterns(rule.files) if p.startswith("*.")), "*.txt")
    suffix: Callable[[str], str] = lambda text: re.sub(r"[*?\[\]]", "x", text)  # noqa: E731
    lines = sample.split("\n")
    raw = f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines)
    path = suffix(name)
    changed = Changed(None, path, raw.encode(), after=sample.encode())
    return check(changed, [replace(rule, files="*")])
