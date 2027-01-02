"""Keys, tokens and passwords in the lines that a patch or a commit adds. No Qt here.

Known formats are certain enough to name. Everything else is a guess from the name of a value and
from how random it looks, so a finding is a question to the user and never a verdict."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from . import cancel

MAX_FOUND = 200
MAX_LINE = 20000
# lines are searched in blocks, so other threads get their turn
BLOCK = 64 * 1024


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern
    # one of these has to be in the text, which is much faster to look for
    hints: tuple[str, ...]
    # guesses are checked for placeholders and for how random they look
    guess: bool = False


@dataclass(frozen=True)
class Leak:
    path: str
    line: int
    kind: str
    # the value with its middle left out. The value itself is never kept
    shown: str
    # recognizes the same value again
    mark: str
    guess: bool = False
    # of an earlier commit that is not pushed yet
    commit: str = ""
    # a word of the user that must not get into this repository, and no secret
    private: bool = False

    @property
    def place(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where} in {self.commit}" if self.commit else where


@dataclass(frozen=True)
class Added:
    """The new lines of a file."""

    path: str
    lines: tuple[tuple[int, str], ...] = ()
    new: bool = False
    commit: str = ""
    # no file had this name before
    named: bool = False
    # the content of a binary file
    binary: bytes = field(default=b"", repr=False)


def _rule(name: str, pattern: str, *hints: str, guess: bool = False) -> Rule:
    return Rule(name, re.compile(pattern), hints, guess)


# the group `value` is the secret, or else the whole match is
RULES = (
    _rule(
        "GitHub token", r"\bgh[pousr]_[A-Za-z0-9]{36,255}\b", "ghp_", "gho_", "ghu_", "ghs_", "ghr_"
    ),
    _rule("GitHub token", r"\bgithub_pat_[A-Za-z0-9_]{60,255}\b", "github_pat_"),
    _rule(
        "GitLab token",
        r"\bgl(?:pat|ptt|dt|rt|cbt)-[\w.-]{20,300}",
        "glpat-",
        "glptt-",
        "gldt-",
        "glrt-",
        "glcbt-",
    ),
    _rule(
        "AWS access key", r"\b(?:AKIA|ASIA|ABIA|ACCA)[A-Z2-7]{16}\b", "AKIA", "ASIA", "ABIA", "ACCA"
    ),
    _rule("Google API key", r"\bAIza[\w-]{35}(?![\w-])", "AIza"),
    _rule("Google client secret", r"\bGOCSPX-[\w-]{28}(?![\w-])", "GOCSPX-"),
    _rule("Anthropic key", r"\bsk-ant-[\w-]{20,300}", "sk-ant-"),
    _rule(
        "OpenAI key",
        r"\bsk-(?:proj|svcacct|admin)-[\w-]{20,300}",
        "sk-proj-",
        "sk-svcacct-",
        "sk-admin-",
    ),
    _rule("OpenAI key", r"\bsk-[A-Za-z0-9]{20}T3BlbkFJ[A-Za-z0-9]{20}\b", "T3BlbkFJ"),
    _rule("OpenRouter key", r"\bsk-or-v1-[0-9a-f]{64}\b", "sk-or-v1-"),
    _rule("Hugging Face token", r"\bhf_[A-Za-z0-9]{34}\b", "hf_"),
    _rule("Stripe key", r"\b[sr]k_live_[A-Za-z0-9]{16,250}\b", "sk_live_", "rk_live_"),
    _rule("Slack token", r"\bxox[abeoprs]-[\w-]{20,300}", "xox"),
    _rule(
        "Slack webhook",
        r"https://hooks\.slack\.com/(?:services|workflows|triggers)/[\w/+-]{20,200}",
        "hooks.slack.com",
    ),
    _rule(
        "Discord webhook",
        r"https://(?:\w{2,10}\.)?discord(?:app)?\.com/api/webhooks/\d{17,20}/[\w-]{60,100}",
        "/api/webhooks/",
    ),
    _rule(
        "Discord bot token", r"(?<![\w-])[MNO][\w-]{23,27}\.[\w-]{6}\.[\w-]{27,40}(?![\w-])", "."
    ),
    _rule("Telegram bot token", r"(?<!\d)\d{8,10}:AA[\w-]{33}(?![\w-])", ":AA"),
    _rule("npm token", r"\bnpm_[A-Za-z0-9]{36}\b", "npm_"),
    _rule("PyPI token", r"\bpypi-AgE[\w-]{50,300}", "pypi-AgE"),
    _rule("NuGet key", r"\boy2[a-z0-9]{43}\b", "oy2"),
    _rule("SendGrid key", r"\bSG\.[\w-]{22}\.[\w-]{43}(?![\w-])", "SG."),
    _rule("DigitalOcean token", r"\bdo[oprt]_v1_[0-9a-f]{64}\b", "_v1_"),
    _rule("Azure storage key", r"AccountKey=(?P<value>[A-Za-z0-9+/]{86}==)", "AccountKey="),
    _rule("JSON Web Token", r"\beyJ[\w-]{10,2000}\.eyJ[\w-]{10,4000}\.[\w-]{20,1000}", "eyJ"),
    _rule("PuTTY key", r"^PuTTY-User-Key-File-\d: \S+", "PuTTY-User-Key-File"),
    _rule(
        "Password in a URL",
        r"\b[a-zA-Z][a-zA-Z0-9+.-]{1,20}://[^\s:/@\"'<>]{0,64}:(?P<value>[^\s@/\"'<>]{3,128})@[\w.-]",
        "://",
        guess=True,
    ),
)

_NAMES = (
    r"(?:pass(?:word|wd|phrase|code)?|pwd|secret|token|credentials?|"
    r"(?:api|access|auth|private|secret|encryption|signing|license|client|account|master)[_-]?key)"
)
# name = "value", name: "value", name => "value", <add key="name" value="value"
_QUOTED = re.compile(
    rf"(?i)(?<![\w.-])(?P<name>[\w.-]{{0,60}}{_NAMES}[\w-]{{0,20}})[\"']?\]?\s{{0,20}}"
    r"(?::=|=>|[:=]|\bvalue\s{0,3}=)\s{0,20}(?:[a-z_:]{0,12}\(\s?)?(?:[LuUbrR@$]|u8)?"
    r"(?P<quote>[\"'`])(?P<value>[^\"'`\r\n]{6,300})(?P=quote)"
)
_XML = re.compile(
    rf"(?i)[\"'](?P<name>[\w.:-]{{0,40}}{_NAMES}[\w-]{{0,20}})[\"']\s{{1,9}}value\s{{0,3}}=\s{{0,3}}"
    r"(?P<quote>[\"'])(?P<value>[^\"'\r\n]{6,300})(?P=quote)"
)
_PLAIN = re.compile(
    rf"(?i)^\s{{0,40}}(?:export\s{{1,5}}|set\s{{1,5}}|-\s{{1,5}})?(?P<name>[\w.-]{{0,40}}{_NAMES}[\w-]{{0,20}})"
    r"\s{0,20}[:=]\s{0,20}(?P<value>[^\s\"'`#;]{6,300})\s*(?:[#;].*)?$"
)
_CONNECTION = re.compile(r"(?i)(?:\bpassword|\bpwd)\s?=\s?(?P<value>[^;\"'\s]{4,128})")
_CONNECTED = re.compile(r"(?i)\b(?:server|host|data source|uid|user id|username|user)\s?=")
_SQL = re.compile(r"(?i)\bidentified\s+(?:with\s+\S+\s+)?by\s+'(?P<value>[^'\r\n]{4,128})'")
_WORD = re.compile(rf"(?i){_NAMES}|identified")
# names that only sound like it
_HARMLESS_NAME = re.compile(
    r"(?i)public|hash|digest|checksum|salt_?len|length|count|limit|field|label|column|param|header|"
    r"placeholder|hint|regex|pattern|prompt|title|message|error|url|uri|path|file|dir|type|"
    r"format|policy|reset|forgot|(?:key|token|secret|password)_?(?:name|id)$|tokeniz|expir"
)
_PLACEHOLDER = re.compile(
    r"(?i)example|sample|change.?me|placeholder|dummy|redacted|your|insert|replace|\bhere\b|"
    r"todo|xxx|\*\*\*|\.\.\.|…|1234567|abcdef|<[^>]*>|\$\{|\{\{|\$\(|%\w+%|^%|^\$\w+$|^\{.*\}$|^@"
)
# settings.Password
_CODE = re.compile(r"\w+(?:\.[A-Za-z_]\w*)+[,;]?")
_PLAIN_FILES = (
    ".env",
    ".ini",
    ".cfg",
    ".conf",
    ".config",
    ".properties",
    ".yml",
    ".yaml",
    ".toml",
    ".txt",
    ".sh",
    ".bat",
    ".cmd",
    ".npmrc",
    ".pypirc",
    ".service",
)
_KEY_BEGIN = re.compile(r"-----BEGIN (?:[A-Z0-9]{2,12} ){0,3}PRIVATE KEY(?: BLOCK)?-----")
_KEY_BODY = re.compile(r"[A-Za-z0-9+/=]{40,}|^(?:Proc-Type|DEK-Info|Version|Comment): ")
_KEY_FILES = (".pfx", ".p12", ".jks", ".keystore", ".kdbx", ".ppk")
_KEY_NAMES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".git-credentials", ".netrc", "_netrc")
_ENV_TEMPLATE = ("example", "sample", "template", "dist", "defaults", "schema")


def mark_of(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()[:24]


def masked(value: str) -> str:
    """Enough to recognize a value, too little to use it."""
    keep = 4 if len(value) >= 20 else 1
    return f"{value[:keep]}…{value[-keep:]}" if keep > 1 else f"{value[:1]}…"


def randomness(value: str) -> float:
    """Bits per character."""
    size = len(value)
    return -sum(n / size * math.log2(n / size) for n in Counter(value).values()) if size else 0.0


def _is_placeholder(value: str) -> bool:
    return bool(_PLACEHOLDER.search(value)) or len(set(value)) < 4


def _likely(name: str, value: str) -> bool:
    """Whether a value with a telling name could be a real one."""
    if _HARMLESS_NAME.search(name) or _is_placeholder(value) or re.search(r"\s", value):
        return False
    if value.casefold() in name.casefold():
        return False
    # a call, a path, a name in the code or a URL
    if re.search(r"[()\[\]]|^[./~\\]|^[A-Z]:\\|://", value) or _CODE.fullmatch(value):
        return False
    digits = any(c.isdigit() for c in value)
    letters = any(c.isalpha() for c in value)
    signs = any(not c.isalnum() and c not in "_-. " for c in value)
    if re.search(r"(?i)pass|pwd", name):
        return letters and (digits or signs) and randomness(value) >= 2.2
    return len(value) >= 16 and digits and letters and randomness(value) >= 3.2


def _guesses(line: str, path: str) -> Iterator[tuple[int, str, str]]:
    """(position, kind, value) of values in a line that only their name gives away."""
    for pattern in (_QUOTED, _XML):
        for match in pattern.finditer(line):
            if _likely(match["name"], match["value"]):
                yield match.start("value"), _kind(match["name"]), match["value"]
    for match in _SQL.finditer(line):
        if not _is_placeholder(match["value"]):
            yield match.start("value"), "Password", match["value"]
    if ";" in line and _CONNECTED.search(line):
        for match in _CONNECTION.finditer(line):
            value = match["value"]
            if not _is_placeholder(value) and "{" not in value and not _CODE.fullmatch(value):
                yield match.start("value"), "Password", match["value"]
    name = PurePosixPath(path).name.casefold()
    plain = name in _PLAIN_FILES or name.startswith(".env")
    if plain or PurePosixPath(name).suffix in _PLAIN_FILES:
        match = _PLAIN.match(line) if len(line) < 1000 else None
        if match and _likely(match["name"], match["value"]):
            yield match.start("value"), _kind(match["name"]), match["value"]


def _kind(name: str) -> str:
    low = name.casefold()
    return "Password" if "pass" in low or "pwd" in low else "Token" if "token" in low else "Key"


def _search(text: str, path: str) -> Iterator[tuple[int, str, str, bool]]:
    for rule in RULES:
        if not any(hint in text for hint in rule.hints):
            continue
        for match in rule.pattern.finditer(text):
            value = match["value"] if "value" in rule.pattern.groupindex else match[0]
            weak = _is_placeholder(value) or (not rule.guess and randomness(value) < 2.8)
            if not weak and not (rule.guess and value.startswith(("{", "$", "%"))):
                yield match.start(), rule.name, value, rule.guess
    if _WORD.search(text) is None:
        return
    start = 0
    for line in text.split("\n"):
        if _WORD.search(line):
            for position, kind, value in _guesses(line, path):
                yield start + position, kind, value, True
        start += len(line) + 1


def _blocks(lines: tuple[tuple[int, str], ...]) -> Iterator[list[tuple[int, str]]]:
    block: list[tuple[int, str]] = []
    size = 0
    for number, line in lines:
        # a long line is cut into overlapping pieces
        for start in range(0, max(1, len(line)), MAX_LINE - 1000):
            piece = line[start : start + MAX_LINE]
            block.append((number, piece))
            size += len(piece)
        if size >= BLOCK:
            yield block
            block, size = [], 0
    if block:
        yield block


def _key_file(added: Added) -> str:
    name = PurePosixPath(added.path).name.casefold()
    if PurePosixPath(name).suffix in _KEY_FILES:
        return "Key file"
    if name in _KEY_NAMES:
        return "Private key" if name.startswith("id_") else "Saved sign-in"
    if name == ".env" or (name.startswith(".env.") and not name.endswith(_ENV_TEMPLATE)):
        filled = any(re.match(r"\s*(?:export\s+)?\w+\s*=\s*\S", line) for _, line in added.lines)
        return "Environment file" if filled else ""
    return ""


def in_added(files: Iterable[Added], ignored: Iterable[str] = ()) -> tuple[Leak, ...]:
    """What looks like a secret in new lines, known formats first."""
    found: dict[tuple[str, str], Leak] = {}
    known = set(ignored)

    def add(added: Added, line: int, kind: str, value: str, shown: str, guess: bool):
        mark = mark_of(value)
        key = (added.path, mark)
        # the first rule that finds a value has the best name for it
        if mark not in known and key not in found and len(found) < MAX_FOUND:
            found[key] = Leak(added.path, line, kind, shown, mark, guess, added.commit)

    for added in files:
        cancel.check()
        special = _key_file(added) if added.new else ""
        if special:
            add(added, 0, special, f"file {added.path}", "", False)
        if added.binary:
            for block in range(0, len(added.binary), BLOCK * 16):
                cancel.check()
                text = added.binary[block : block + BLOCK * 16 + 1000].decode("latin-1")
                for _, kind, value, guess in _known_only(text):
                    add(added, 0, kind, value, masked(value), guess)
            continue
        _private_keys(added, add)
        for block in _blocks(added.lines):
            cancel.check()
            text = "\n".join(line for _, line in block)
            starts, position = [], 0
            for _, line in block:
                starts.append(position)
                position += len(line) + 1
            for position, kind, value, guess in _search(text, added.path):
                add(added, block[_row(starts, position)][0], kind, value, masked(value), guess)
    return tuple(sorted(found.values(), key=lambda leak: leak.guess))


def _known_only(text: str):
    for rule in RULES:
        # the short formats would match by chance in random bytes
        if rule.guess or rule.hints == (".",) or not any(hint in text for hint in rule.hints):
            continue
        for match in rule.pattern.finditer(text):
            value = match["value"] if "value" in rule.pattern.groupindex else match[0]
            if not _is_placeholder(value) and randomness(value) >= 2.8:
                yield match.start(), rule.name, value, False


def _row(starts: list[int], position: int) -> int:
    from bisect import bisect_right

    return bisect_right(starts, position) - 1


def _private_keys(added: Added, add):
    """The first line alone may be code that looks for keys, so the next one counts too."""
    lines = added.lines
    for i, (number, line) in enumerate(lines):
        if "PRIVATE KEY" not in line:
            continue
        match = _KEY_BEGIN.search(line)
        if match is None:
            continue
        body = line[match.end() :] + "\n" + "\n".join(text for _, text in lines[i + 1 : i + 4])
        inside = next(
            (m for part in body.split("\n") if (m := _KEY_BODY.search(part.strip(" \t\"'\\+,")))),
            None,
        )
        if inside is not None:
            add(added, number, "Private key", body[:400], "", False)


# from Git to new lines

_HUNK = re.compile(rb"@@@* (?:-\d+(?:,\d+)? )+\+(\d+)(?:,(\d+))? @@@*")
_COMMIT, _AUTHOR = b"\0commit ", b"\0author "
# what stands for the path of these parts of a commit
MESSAGE, AUTHOR = "commit message", "commit author"


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", "replace").rstrip("\r")


def _path(raw: bytes) -> str:
    """The name after +++, without the quotes and escapes Git uses for unusual ones."""
    raw = raw.rstrip(b"\t\r")
    if raw.startswith(b'"') and raw.endswith(b'"'):
        escapes = {
            b"n": b"\n",
            b"t": b"\t",
            b"r": b"\r",
            b"a": b"\a",
            b"b": b"\b",
            b"f": b"\f",
            b"v": b"\v",
        }
        raw = re.sub(
            rb"\\([0-7]{3}|.)",
            lambda m: bytes([int(m[1], 8) & 255]) if m[1].isdigit() else escapes.get(m[1], m[1]),
            raw[1:-1],
        )
    return raw.removeprefix(b"b/").decode("utf-8", "surrogateescape")


def added_lines(diff: bytes) -> Iterator[Added]:
    """The new lines in the output of `git diff` or `git log -p`, also of merges."""
    path, new, named, commit = "", False, False, ""
    lines: list[tuple[int, str]] = []
    # lines that are left in the hunk, the next line number and the columns in front of a line
    left, number, columns = 0, 0, 1
    message = False

    def finish() -> Iterator[Added]:
        if path and (lines or new or named):
            yield Added(path, tuple(lines), new, commit, new or named)

    for raw in diff.split(b"\n"):
        if left > 0 and not raw.startswith(_COMMIT):
            signs = raw[:columns]
            if raw[:1] == b"\\" or b"-" in signs:
                continue
            if b"+" in signs:
                lines.append((number, _text(raw[columns:])))
            number += 1
            left -= 1
            continue
        if raw.startswith(_COMMIT):
            yield from finish()
            lines, new = [], True
            commit = raw[len(_COMMIT) :].decode("ascii", "replace").strip()
            path, number, message = MESSAGE, 0, True
            new = named = False
        elif raw.startswith(b"\0"):
            yield from finish()
            path, lines, message = "", [], False
            if raw.startswith(_AUTHOR):
                yield Added(AUTHOR, ((1, _text(raw[len(_AUTHOR) :])),), False, commit)
        elif message:
            number += 1
            lines.append((number, _text(raw)))
        elif raw.startswith((b"diff --git ", b"diff --cc ", b"diff --combined ")):
            yield from finish()
            path, lines, new, named = "", [], False, False
            if raw.startswith(b"diff --git "):
                # binary and empty files have no line with their name alone
                head = raw[len(b"diff --git ") :].rstrip(b"\r")
                half = len(head) // 2
                path = _path(head[half + 1 :]) if head[half : half + 1] == b" " else ""
        elif raw.startswith(b"new file mode"):
            new = True
        elif raw.startswith((b"rename to ", b"copy to ")):
            named = True
        elif raw.startswith(b"+++ "):
            path = "" if raw.rstrip(b"\r") == b"+++ /dev/null" else _path(raw[4:])
        elif raw.startswith(b"deleted file mode"):
            path = ""
        elif match := _HUNK.match(raw):
            columns = len(raw) - len(raw.lstrip(b"@")) - 1
            number = int(match[1])
            left = int(match[2]) if match[2] is not None else 1
    yield from finish()


def is_binary(content: bytes) -> bool:
    return b"\0" in content[:8000]


def added_file(path: str, content: bytes, new: bool) -> Added:
    """A whole file that counts as new."""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = content.decode("utf-16", "replace")
    elif is_binary(content):
        return Added(path, new=new, binary=content, named=new)
    else:
        text = content.decode("utf-8", "replace")
    return Added(path, tuple(enumerate(text.split("\n"), 1)), new, named=new)


def patch_files(patch, after: dict[str, bytes | None] | None = None) -> Iterator[Added]:
    """The new lines of a patch, and its binary files as they are afterwards."""
    contents = after or {}
    for change in patch.files:
        if change.new is None:
            continue
        new = change.old is None or change.kind in ("Added", "Copied")
        if change.binary:
            yield added_file(change.new, contents.get(change.new) or b"", new)
            continue
        lines = next(iter(added_lines(change.raw)), None)
        named = new or change.old != change.new
        yield Added(change.new, lines.lines if lines else (), new, named=named)


def in_patch(patch, after: dict[str, bytes | None] | None = None, ignored=()) -> tuple[Leak, ...]:
    return in_added(patch_files(patch, after), ignored)
