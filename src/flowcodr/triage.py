"""Sorts the files of a patch for reading: what can do harm first, the rest by what it is. No Qt.

Every sign of a risk is found in the changed lines alone, so it says where to look and never that
something is wrong. What counts can be chosen, see `Order`."""

from __future__ import annotations

import fnmatch
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath

from .changed import Changed
from .symbols import CodeFile, Scope, family

RISKY = "risky"


@dataclass(frozen=True)
class Group:
    name: str
    text: str
    icon: str
    tone: str


GROUPS = (
    Group(RISKY, "Important", "alert", "warn"),
    Group("database", "Database", "database", "violet"),
    Group("code", "Code", "braces", "signal"),
    Group("interface", "Interface", "layout", "signal"),
    Group("tests", "Tests", "test", "ok"),
    Group("build", "Build", "hammer", "warn"),
    Group("settings", "Settings", "sliders", "dim"),
    Group("docs", "Docs", "book", "dim"),
    Group("assets", "Pictures and data", "image", "dim"),
    Group("generated", "Generated", "refresh", "faint"),
)
GROUP = {group.name: group for group in GROUPS}


@dataclass(frozen=True)
class Sign:
    """One kind of risk. A higher weight comes first."""

    name: str
    text: str
    weight: int
    on: bool = True
    # for a name that is not clear by itself
    tip: str = ""


SIGNS = (
    Sign("checks", "Checks removed", 9, tip="An if that leaves, an assert or a validation is gone"),
    Sign("layout", "Structs changed", 8, tip="A member of a struct, class or enum is new or gone"),
    Sign("database", "SQL changed", 8),
    Sign("deleted", "Code deleted", 7, tip="A whole file with code is gone"),
    Sign("tests", "Tests removed", 7),
    Sign("access", "Sign-in and keys", 6, tip="Passwords, tokens, permissions and encryption"),
    Sign(
        "process",
        "Programs started",
        5,
        tip="Runs another program, loads a library or evaluates text",
    ),
    Sign("memory", "Raw memory", 4, tip="C and C++ with memcpy, casts and arrays from new"),
    Sign("threads", "Threads and locks", 4),
    Sign("build", "Build changed", 3, False, "Project files and build scripts"),
    Sign("paths", "Own paths", 10),
)
SIGN = {sign.name: sign for sign in SIGNS}


@dataclass(frozen=True)
class Reason:
    sign: str
    text: str
    # of the first place, 0 when it is the whole file
    line: int = 0
    after: bool = True
    more: int = 0


@dataclass(frozen=True)
class Verdict:
    group: str
    reasons: tuple[Reason, ...] = ()

    @property
    def weight(self) -> int:
        return sum(SIGN[reason.sign].weight for reason in self.reasons)


@dataclass(frozen=True)
class Section:
    """Files of their own, chosen by the user."""

    name: str
    files: str


@dataclass(frozen=True)
class Order:
    """How the user wants to read a patch. Wrong values fall back to the defaults."""

    # lines between the kinds of files
    sections: bool = True
    # files with a sign of a risk before all others
    risky: bool = True
    signs: frozenset[str] = frozenset(sign.name for sign in SIGNS if sign.on)
    # patterns of files that are always risky, and of files that never are
    always: str = ""
    never: str = ""
    groups: tuple[str, ...] = tuple(group.name for group in GROUPS[1:])
    own: tuple[Section, ...] = field(default=())

    @classmethod
    def load(cls, data) -> Order:
        data, usual = data if isinstance(data, dict) else {}, cls()
        values = {
            name: data[name] if isinstance(data.get(name), bool) else getattr(usual, name)
            for name in ("sections", "risky")
        }
        for name in ("always", "never"):
            values[name] = data[name] if isinstance(data.get(name), str) else ""
        if isinstance(data.get("signs"), list):
            values["signs"] = frozenset(name for name in data["signs"] if name in SIGN)
        own = []
        for row in data["own"] if isinstance(data.get("own"), list | tuple) else ():
            if isinstance(row, dict) and all(
                isinstance(row.get(n), str) for n in ("name", "files")
            ):
                if row["name"].strip():
                    own.append(Section(row["name"].strip(), row["files"]))
        values["own"] = tuple(own)
        known = [*usual.groups, *(own_name(section) for section in own)]
        chosen = data["groups"] if isinstance(data.get("groups"), list | tuple) else []
        kept = [name for name in dict.fromkeys(n for n in chosen if isinstance(n, str))]
        kept = [name for name in kept if name in known]
        # a section that is new in this version goes to its usual neighbor
        for at, name in enumerate(known):
            if name not in kept:
                before = [n for n in known[:at] if n in kept]
                kept.insert(kept.index(before[-1]) + 1 if before else 0, name)
        values["groups"] = tuple(kept)
        return cls(**values)

    def dump(self) -> dict:
        return asdict(self) | {"signs": sorted(self.signs)}

    def name_of(self, group: str) -> str:
        return GROUP[group].text if group in GROUP else group.removeprefix(OWN)

    def icon_of(self, group: str) -> tuple[str, str]:
        found = GROUP.get(group)
        return (found.icon, found.tone) if found else ("bookmark", "signal")


OWN = "own:"


def own_name(section: Section) -> str:
    return OWN + section.name


def patterns(text: str) -> list[str]:
    """The single patterns of a field such as `*.cpp; src/net`."""
    return [part.strip().replace("\\", "/") for part in re.split(r"[;,\n]", text) if part.strip()]


def fits(path: str, wanted: list[str]) -> bool:
    """Whether one of the patterns means this file. One without a slash looks at every part of the
    path, so `tests` is the folder and `*.sql` the ending."""
    low = path.casefold()
    parts = low.split("/")
    for pattern in wanted:
        pattern = pattern.casefold()
        if "/" not in pattern:
            if any(fnmatch.fnmatchcase(part, pattern) for part in parts):
                return True
            continue
        pattern = pattern.strip("/")
        if fnmatch.fnmatchcase(low, pattern) or fnmatch.fnmatchcase(low, f"{pattern}/*"):
            return True
    return False


# what a file is

_DOCS = frozenset(".md .markdown .rst .txt .adoc .pdf .docx .rtf .chm .1 .tex".split())
_ASSETS = frozenset(
    ".png .jpg .jpeg .gif .bmp .svg .webp .ico .cur .tga .dds .psd .ttf .otf .woff .woff2 .wav "
    ".mp3 .ogg .mp4 .bin .dat .csv .zip .7z .res .pak .glb .fbx .obj".split()
)
_INTERFACE = frozenset(
    ".ui .qss .qml .xaml .axaml .css .scss .less .html .htm .cshtml .razor .vue .svelte .rc "
    ".resx .resw .ts_ui .dlg .ftl .po".split()
)
_BUILD = frozenset(
    ".vcxproj .csproj .fsproj .vbproj .wixproj .sln .slnx .slnf .props .targets .filters .cmake "
    ".ruleset .nuspec .pubxml .gradle .spec .iss .nsi .cmd .bat .ps1 .sh .mak .def .natvis".split()
)
_BUILD_NAMES = frozenset(
    "cmakelists.txt makefile dockerfile pyproject.toml setup.py setup.cfg requirements.txt "
    "package.json cargo.toml go.mod nuget.config global.json packages.config directory.build.props "
    "directory.packages.props .gitignore .gitattributes .gitmodules .editorconfig .clang-format "
    ".clang-tidy .dockerignore vcpkg.json conanfile.txt conanfile.py tox.ini".split()
)
_SETTINGS = frozenset(
    ".json .jsonc .ini .toml .yml .yaml .cfg .conf .config .xml .reg .env .properties .plist".split()
)
_GENERATED = re.compile(
    r"(?:^|/)(?:package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|cargo\.lock|uv\.lock"
    r"|packages\.lock\.json|go\.sum|[^/]*\.(?:g|g\.i|designer|generated)\.(?:cs|cpp|h|vb)"
    r"|(?:moc|ui|qrc)_[^/]*\.(?:cpp|h|py)|[^/]*_generated\.[^/]*|[^/]*\.min\.(?:js|css)"
    r"|[^/]*(?:_pb2|\.pb)\.(?:py|h|cc)|(?:node_modules|vendor|third_party|3rdparty)/.*)$"
)
_TEST = re.compile(
    r"(?:^|/)(?:(?:[^/]*[._-])?(?:unit)?tests?|specs?|__tests__|[^/]*[a-z0-9]Tests?)/"
    r"|(?:^|/)(?:test_[^/]*|[^/]*(?:_test|_tests|\.test|\.spec|(?<=[a-z0-9])Tests?))\.[a-zA-Z]+$"
)


def kind_of(path: str, binary: bool = False) -> str:
    """The group a file belongs to by its name."""
    low = path.casefold()
    name, suffix = PurePosixPath(low).name, PurePosixPath(low).suffix
    if _GENERATED.search(low):
        return "generated"
    if suffix == ".sql" or "/migrations/" in f"/{low}":
        return "database"
    if low.startswith(".github/workflows/") or name in _BUILD_NAMES or suffix in _BUILD:
        return "build"
    if suffix in _ASSETS:
        return "assets"
    if _TEST.search(path) or _TEST.search(low):
        return "tests"
    if suffix in _INTERFACE:
        return "interface"
    if family(path):
        return "code"
    if suffix in _DOCS or name in (
        "license",
        "copying",
        "notice",
        "authors",
        "changelog",
        "readme",
    ):
        return "docs"
    if suffix in _SETTINGS:
        return "settings"
    return (
        "assets" if binary else "code" if suffix in (".inc", ".rs", ".go", ".java") else "settings"
    )


# signs of a risk

_GUARD = re.compile(
    r"\b(?:assert\w*|static_assert|_?ASSERT[E_]?\w*|VERIFY\w*|CHECK\w*|Require\w*|Expects|Ensures"
    r"|throw|raise|abort|__try|__except|catch|except|ThrowIf\w*|Debug\.Assert"
    r"|[Vv]alidate\w*|[Vv]erify\w*|[Cc]heck(?!State|Box|ed|able)[A-Z]\w*(?=\s*\()|check_\w+(?=\s*\()|[Ss]anitize\w*|[Ee]nsure\w*)\b"
)
_IF = re.compile(r"^\W*(?:else\s+|\}\s*else\s+)?(?:if|elif|unless)\b")
_LEAVES = re.compile(r"\b(?:return|break|continue|goto|throw|raise|exit|co_return|ExitLoop)\b")
_STATEMENT = re.compile(
    r"\b(?:ALTER\s+(?:TABLE|DATABASE|PROCEDURE|VIEW|USER)|CREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMPORARY\s+)?"
    r"(?:TABLE|(?:UNIQUE\s+)?INDEX|PROCEDURE|FUNCTION|TRIGGER|VIEW|EVENT|USER)"
    r"|DROP\s+(?:TABLE|DATABASE|SCHEMA|COLUMN|INDEX|PROCEDURE|FUNCTION|TRIGGER|VIEW|USER|EVENT|PARTITION"
    r"|CONSTRAINT|FOREIGN|PRIMARY)|TRUNCATE\s+(?:TABLE\s+)?[\w`.]+"
    r"|DELETE\s+FROM\s+\S+|INSERT\s+(?:IGNORE\s+)?INTO\s+\S+|REPLACE\s+INTO\s+\S+|UPDATE\s+[`\w.\[\]]+\s+SET"
    r"|SELECT\s+.+?\s+FROM\s+\S+|GRANT\s+\w+|REVOKE\s+\w+)",
    re.IGNORECASE,
)
_LOSES = re.compile(
    r"\b(?:DROP\s+(?:TABLE|DATABASE|SCHEMA|COLUMN|PARTITION|USER)|TRUNCATE\s+(?:TABLE\s+)?[\w`.]+"
    r"|DELETE\s+FROM\s+\S+)",
    re.IGNORECASE,
)
_MEMORY = re.compile(
    r"\b(?:mem(?:cpy|move|set|cmp)|RtlCopyMemory|CopyMemory|str(?:n?cpy|n?cat|len)|w?sprintf|vsprintf"
    r"|l?strcpy[AW]?|lstrcat[AW]?|wcs(?:cpy|cat)|gets|reinterpret_cast|const_cast|malloc|calloc|realloc|free|alloca"
    r"|VirtualProtect(?:Ex)?|VirtualAlloc(?:Ex)?|WriteProcessMemory|ReadProcessMemory|unsafe|stackalloc"
    r"|Marshal\.(?:Copy|AllocHGlobal|FreeHGlobal|PtrToStructure|StructureToPtr)|MemoryMarshal|Unsafe\.\w+"
    r"|__asm|_asm)\b|\bdelete(?:\s*\[\s*\])?\s+\w|\bnew\s+\w[\w:]*\s*\["
)
_THREADS = re.compile(
    r"\b(?:std\s*::\s*(?:thread|jthread|mutex|\w*_mutex|atomic\w*|lock_guard|unique_lock|scoped_lock"
    r"|condition_variable\w*|async)|mutex|CRITICAL_SECTION|(?:Enter|Leave|TryEnter)CriticalSection|SRWLOCK"
    r"|(?:Acquire|Release)SRWLock\w+|Interlocked\w*|(?:Create|Suspend|Resume|Terminate)Thread|_beginthread\w*"
    r"|WaitFor(?:Single|Multiple)Objects?\w*|volatile|Monitor\.\w+|SemaphoreSlim|ConcurrentDictionary"
    r"|Task\.(?:Run|WhenAll|WhenAny|Wait)|ConfigureAwait|threading\.\w+|multiprocessing|asyncio\.\w+|QThread\w*)\b"
    r"|\block\s*\("
)
_ACCESS = re.compile(
    r"(?i)(?<![a-z])(?:password|passwd|secret|credential|api_?key|private_?key|authori[sz]|authentic"
    r"|permission|privilege|is_?admin|log_?in(?![a-z])|sign_?in(?![a-z])|session_?id|encrypt|decrypt"
    r"|crypto|certificate|bcrypt|argon2|hmac|allow_?anonymous|jwt|oauth"
    r"|(?:access|auth|bearer|refresh|csrf|session|security)_?token)"
    r"|(?<=[a-z])(?:Password|Secret|Credential|ApiKey|PrivateKey|Permission|Privilege|Token(?![a-z]))"
)
_PROCESS = re.compile(
    r"\b(?:CreateProcess(?:AsUser|WithLogon)?[AW]?|ShellExecute(?:Ex)?[AW]?|WinExec|(?<![.>])_?w?system(?=\s*\()|_?popen|execv\w*"
    r"|subprocess\.\w+|os\.(?:system|popen|exec\w*|spawn\w*|startfile)|Process\.Start|ProcessStartInfo"
    r"|QProcess|ShellExecuteWait|RunWait|LoadLibrary(?:Ex)?[AW]?|CreateRemoteThread|DllImport|Assembly\.Load\w*"
    r"|Invoke-Expression)\b|(?<![\w.])(?:eval|exec|Run)\s*\("
)
_TEST_BEGIN = re.compile(
    r"^\s*(?:(?:async\s+)?def\s+test\w*|TEST(?:_[FP]|_CASE|_METHOD)?\s*\(|\[(?:Fact|Theory|Test|TestMethod"
    r"|TestCase)\b|(?:it|test)\s*\(\s*['\"])"
)
_TEST_OFF = re.compile(
    r"\bpytest\.mark\.(?:skip|xfail)\b|\bunittest\.skip|\bDISABLED_\w+|\bSkip\s*=\s*\"|\[Ignore\b|\b(?:it|test)\.skip\b"
)
_MEMBER = re.compile(
    r"^\s*(?!\s|(?:return|using|typedef|friend|goto|break|case|delete|throw|else|if|for|while)\b)"
    r"(?:\[[^\]]*\]\s*)*[\w:<>,\s*&?.\[\]]+?[\s*&]\w+\s*(?:\[[^\]]*\]\s*)*(?::\s*\d+\s*)?(?:=[^;]*|\{[^}]*\})?\s*[;,]"
)
_PACKING = re.compile(
    r"#\s*pragma\s+pack\b|\balignas\s*\(|\b__declspec\s*\(\s*align|\bStructLayout\b|\bFieldOffset\b"
)


# lines under a condition that are looked at
BODY = 12


def _plain(line: str) -> str:
    return " ".join(line.split())


def _first(lines: list[tuple[int, str]]) -> tuple[int, int]:
    return (lines[0][0], len(lines) - 1) if lines else (0, 0)


def _as_code(changed: Changed, after: bool, strings: bool = True) -> list[tuple[int, str]]:
    """The changed lines of a side without their comments, and without the text in quotes."""
    lines = changed.added if after else changed.removed
    file = changed.code(after)
    if file is None:
        return list(lines)
    text = file.code if strings else file.masked
    return [(number, _line(text, file, number)) for number, _ in lines]


def _line(text: str, file: CodeFile, number: int) -> str:
    begin = file.offset(number)
    end = text.find("\n", begin)
    return text[begin : end if end >= 0 else len(text)]


def _guards(changed: Changed, after: bool) -> dict[int, str]:
    """Lines that stop wrong values: assertions, errors, and conditions that leave early."""
    raw = changed.added if after else changed.removed
    if not any(_GUARD.search(text) or _IF.search(text) for _, text in raw):
        return {}
    lines = _as_code(changed, after, strings=False)
    found, python = {}, family(changed.path) == "python"
    stays = {_plain(text) for _, text in (changed.removed if after else changed.added)}
    for at, (number, text) in enumerate(lines):
        if _GUARD.search(text):
            found[number] = text
        elif python and not text.rstrip().endswith((":", "(", " and", " or")):
            # the end of a list with a condition
            continue
        elif _IF.search(text) and (
            _LEAVES.search(text) or _guards_body(lines, at, set() if after else stays)
        ):
            found[number] = text
    return found


def _guards_body(lines: list[tuple[int, str]], at: int, stays: set[str]) -> bool:
    """Whether the lines under a condition leave, or are still there without it."""
    number, head = lines[at]
    edge, first = len(head) - len(head.lstrip()), True
    for row, text in lines[at + 1 : at + BODY]:
        if row != number + 1:
            # the next line did not change, so only the condition is gone
            return bool(stays) and first
        number, plain = row, _plain(text)
        if not plain or plain == "{" or plain.startswith(("&&", "||", "and ", "or ")):
            continue
        if len(text) - len(text.lstrip()) <= edge:
            # the end of what belongs to the condition
            return False
        if _LEAVES.search(text) or (first and plain in stays):
            return True
        first = False
    return False


def _removed_checks(changed: Changed) -> Reason | None:
    """Conditions and assertions that are gone. One that was moved or written anew in the same
    place still counts as there."""
    gone = _guards(changed, False)
    if not gone:
        return None
    new = _guards(changed, True)
    kept = Counter(_plain(text) for text in new.values())
    found = []
    for hunk in changed.hunks:
        here = [(n, gone[n]) for n in hunk.old_lines if n in gone]
        left = []
        for number, text in here:
            plain = _plain(text)
            if kept[plain]:
                kept[plain] -= 1
            else:
                left.append(number)
        again = sum(1 for n in hunk.new_lines if n in new)
        # those that only moved are in both numbers
        missing = len(left) - max(0, again - (len(here) - len(left)))
        if missing > 0:
            found += left[:missing]
    if not found:
        return None
    return Reason("checks", "Check removed", found[0], False, len(found) - 1)


def _changed_layout(changed: Changed) -> Reason | None:
    """Members that changed directly inside a struct, class or enum."""
    found = []
    for after in (True, False):
        file = changed.code(after)
        if file is None or file.family not in ("c", "ticked"):
            continue
        lines = changed.added if after else changed.removed
        other = Counter(_plain(t) for _, t in (changed.removed if after else changed.added))
        for number, text in lines:
            # the scopes of a large file take a moment, so only a line that may be a member asks
            if "(" in text and "=" not in text and not _PACKING.search(text):
                continue
            line = _line(file.masked, file, number)
            if _PACKING.search(line):
                found.append((number, after, "Packing"))
                continue
            inside = innermost(file, number)
            if inside is None or inside.kind not in ("class", "struct", "enum"):
                continue
            member = line.strip() if inside.kind == "enum" else _MEMBER.match(line)
            if not member or (inside.kind != "enum" and "(" in line.split("=")[0]):
                continue
            if inside.line == number or line.strip() in ("{", "}", "};"):
                continue
            # only the comment behind it or the spaces changed
            if other[_plain(text)]:
                continue
            found.append((number, after, inside.short))
    if not found:
        return None
    number, after, name = found[0]
    return Reason("layout", f"{name} changed", number, after, len(found) - 1)


def innermost(file: CodeFile, number: int) -> Scope | None:
    """The smallest type or function that covers a line."""
    best = None
    for scope in file.scopes:
        if scope.line > number:
            break
        if scope.last >= number and (best is None or scope.start >= best.start):
            best = scope
    return best


def _lines_with(changed: Changed, pattern: re.Pattern, both: bool = True, part: str = "") -> list:
    """Changed lines that fit. `part` is only `code` or only `strings` of them."""
    found = []
    for after in (True, False) if both else (True,):
        lines = changed.added if after else changed.removed
        hits = [(number, text) for number, text in lines if pattern.search(text)]
        if not hits:
            # most files end here, and nothing of them is read
            continue
        other = Counter(_plain(t) for _, t in (changed.removed if after else changed.added))
        file = changed.code(after)
        for number, text in hits:
            if other[_plain(text)]:
                # moved, or with other spaces
                continue
            if file is not None:
                code = _line(file.masked if part == "code" else file.code, file, number)
                if not pattern.search(code):
                    continue
                if part == "strings" and pattern.search(_line(file.masked, file, number)):
                    continue
            found.append((number, after))
    return found


def _reason(sign: str, text: str, found: list) -> Reason | None:
    return Reason(sign, text, found[0][0], found[0][1], len(found) - 1) if found else None


def _lost_tests(changed: Changed) -> Reason | None:
    if changed.new is None:
        return Reason("tests", "Test file deleted", 0, False)
    names = Counter(_plain(t) for _, t in changed.added if _TEST_BEGIN.search(t))
    gone = [
        (n, False) for n, t in changed.removed if _TEST_BEGIN.search(t) and not names[_plain(t)]
    ]
    if len(gone) > sum(names.values()):
        return _reason("tests", "Test removed", gone)
    off = [(n, True) for n, t in changed.added if _TEST_OFF.search(t)]
    return _reason("tests", "Test turned off", off)


def signs_of(changed: Changed, kind: str, order: Order) -> list[Reason]:
    """Every sign of a risk in a file that the user wants to know about."""
    found: list[Reason | None] = []
    wanted = order.signs
    if "paths" in wanted and order.always and fits(changed.path, patterns(order.always)):
        found.append(Reason("paths", "Own path"))
    if kind in ("generated", "docs", "assets"):
        return [reason for reason in found if reason]
    if kind == "tests":
        if "tests" in wanted:
            found.append(_lost_tests(changed))
        return [reason for reason in found if reason]
    if "deleted" in wanted and changed.new is None and kind != "settings":
        found.append(Reason("deleted", "Deleted", 0, False))
        return [reason for reason in found if reason]
    if "database" in wanted:
        if kind == "database":
            lost = _lines_with(changed, _LOSES, both=False)
            found.append(_reason("database", "Deletes data", lost) or Reason("database", "SQL"))
        elif kind == "code":
            lost = _lines_with(changed, _LOSES, both=False, part="strings")
            found.append(
                _reason("database", "Deletes data", lost)
                or _reason(
                    "database", "SQL changed", _lines_with(changed, _STATEMENT, part="strings")
                )
            )
    if "build" in wanted and kind == "build":
        found.append(Reason("build", "Build changed"))
    if kind in ("code", "interface"):
        if "checks" in wanted:
            found.append(_removed_checks(changed))
        if "layout" in wanted:
            found.append(_changed_layout(changed))
        close = family(changed.path) == "c"
        for name, text, pattern, both, part in (
            ("access", "Sign-in and keys", _ACCESS, True, "code"),
            ("process", "Starts programs", _PROCESS, False, "code"),
            ("memory", "Raw memory", _MEMORY, False, "code"),
            ("threads", "Threads", _THREADS, True, "code"),
        ):
            # Python and others have no raw memory, only functions with the same names
            if name in wanted and (close or name != "memory"):
                found.append(_reason(name, text, _lines_with(changed, pattern, both, part)))
    return [reason for reason in found if reason]


def judged(changed: Changed, order: Order) -> Verdict:
    """The group of one file, and why it is there."""
    path = changed.path
    kind = kind_of(path, changed.binary)
    for section in order.own:
        if fits(path, patterns(section.files)):
            group = own_name(section)
            break
    else:
        group = kind
    if not order.risky or (order.never and fits(path, patterns(order.never))):
        return Verdict(group)
    reasons = signs_of(changed, kind, order)
    reasons.sort(key=lambda reason: -SIGN[reason.sign].weight)
    return Verdict(RISKY, tuple(reasons)) if reasons else Verdict(group)


def arranged(verdicts: list[Verdict], order: Order) -> list[tuple[str, list[int]]]:
    """Groups with the numbers of their files, in the order they are read. Without section lines
    it is one group, with the risky files at its beginning."""
    places = {name: at for at, name in enumerate((RISKY, *order.groups))}
    found: dict[str, list[int]] = {}
    for index, verdict in enumerate(verdicts):
        found.setdefault(verdict.group, []).append(index)
    if RISKY in found:
        found[RISKY].sort(key=lambda index: (-verdicts[index].weight, index))
    if not order.sections:
        risky = found.get(RISKY, [])
        rest = [i for i in range(len(verdicts)) if verdicts[i].group != RISKY]
        return [("", [*risky, *rest])] if verdicts else []
    return sorted(found.items(), key=lambda item: places.get(item[0], len(places)))
