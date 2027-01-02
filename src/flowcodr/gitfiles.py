"""Reads what Git keeps in plain files: the branch, its commit and where it is pulled from.

Starting a program takes longer than reading a few small files, above all on Windows, and these
questions are asked for every repository again and again. Whatever is unusual is answered with
None, and then Git itself has to be asked."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

MAX_CONFIG = 1024 * 1024
MAX_PACKED = 32 * 1024 * 1024
_OID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_SECTION = re.compile(r'\[\s*([A-Za-z0-9.-]+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*\](.*)')
_ENTRY = re.compile(r"([A-Za-z][A-Za-z0-9-]*)\s*(?:=\s*(.*))?$")


@dataclass(frozen=True)
class Upstream:
    """Where a branch is pulled from."""

    # such as origin and refs/heads/main
    remote: str
    ref: str
    # the name of the server's branch here, such as refs/remotes/origin/main
    tracking: str
    url: str

    @property
    def short(self) -> str:
        return self.tracking.removeprefix("refs/remotes/").removeprefix("refs/heads/")


@dataclass(frozen=True)
class Standing:
    """The state of the branch that is checked out."""

    git_dir: Path
    branch: str
    head: str
    # nothing when the branch is pulled from nowhere
    upstream: Upstream | None = None


def git_folder(root: Path) -> Path | None:
    """The folder with the data of Git, also of a worktree or a submodule."""
    place = root / ".git"
    try:
        if place.is_dir():
            return place
        text = place.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return None
    target = text.partition("gitdir:")[2].strip()
    return (root / target).resolve() if target else None


def common_folder(folder: Path) -> Path:
    """Where a worktree shares its data with the others."""
    try:
        return folder / (folder / "commondir").read_text(encoding="utf-8").strip()
    except OSError:
        return folder


def head_of(root: Path) -> str:
    """The commit that is checked out, or nothing."""
    folder = git_folder(root)
    if folder is None:
        return ""
    try:
        text = (folder / "HEAD").read_text(encoding="utf-8").strip()
        return resolved(folder, text[5:].strip()) if text.startswith("ref: ") else text
    except (OSError, ValueError):
        return ""


def resolved(folder: Path, name: str) -> str:
    """The commit of a branch or another ref, or nothing."""
    common = common_folder(folder)
    for place in dict.fromkeys((folder / name, common / name)):
        try:
            text = place.read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            continue
        if text.startswith("ref: "):
            return resolved(folder, text[5:].strip())
        if _OID.fullmatch(text):
            return text
    return _packed(common / "packed-refs").get(name, "")


def _packed(file: Path) -> dict[str, str]:
    try:
        info = file.stat()
    except OSError:
        return {}
    return _packed_refs(file, info.st_mtime_ns, info.st_size) if info.st_size < MAX_PACKED else {}


@lru_cache(maxsize=256)
def _packed_refs(file: Path, _when: int, _size: int) -> dict[str, str]:
    """Kept until Git writes the file again."""
    try:
        lines = file.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    except OSError:
        return {}
    pairs = (line.split(" ", 1) for line in lines if line[:1] not in ("#", "^", ""))
    return {pair[1]: pair[0] for pair in pairs if len(pair) == 2}


Config = dict[tuple[str, str, str], tuple[str, ...]]


def parsed(text: str) -> Config | None:
    """The settings as (section, subsection, name) with all their values. None when the file has
    something this reader leaves to Git."""
    found: dict[tuple[str, str, str], tuple[str, ...]] = {}
    section, part = "", ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line[0] == "[":
            match = _SECTION.match(line)
            if match is None:
                return None
            section = match[1].casefold()
            part = re.sub(r"\\(.)", r"\1", match[2]) if match[2] is not None else ""
            if match[2] is None and "." in section:
                # the old form, such as [branch.main]
                section, _, part = section.partition(".")
            line = match[3].strip()
            if not line or line[0] in "#;":
                continue
        if line.endswith("\\"):
            return None
        match = _ENTRY.match(line)
        if match is None or not section:
            return None
        value = "true" if match[2] is None else _value(match[2])
        if value is None:
            return None
        key = section, part, match[1].casefold()
        found[key] = (*found.get(key, ()), value)
    return found


def _value(text: str) -> str | None:
    """Without quotes, escapes and a remark at the end."""
    if not any(sign in text for sign in '"\\#;'):
        return text.strip()
    shown, quoted, at, kept = [], False, 0, 0
    escapes = {"n": "\n", "t": "\t", "b": "\b", "\\": "\\", '"': '"'}
    while at < len(text):
        sign = text[at]
        if sign == "\\":
            if text[at + 1 : at + 2] not in escapes:
                return None
            shown.append(escapes[text[at + 1]])
            at += 2
            kept = len(shown)
            continue
        if sign == '"':
            quoted = not quoted
            kept = len(shown)
        elif not quoted and sign in "#;":
            break
        else:
            shown.append(sign)
            if quoted or not sign.isspace():
                kept = len(shown)
        at += 1
    return None if quoted else "".join(shown[:kept])


def settings(folder: Path) -> Config | None:
    """What the repository itself sets. None when Git has to be asked."""
    file = common_folder(folder) / "config"
    try:
        info = file.stat()
    except OSError:
        return None
    return _settings(file, info.st_mtime_ns, info.st_size) if info.st_size < MAX_CONFIG else None


@lru_cache(maxsize=2048)
def _settings(file: Path, _when: int, _size: int) -> Config | None:
    try:
        found = parsed(file.read_text(encoding="utf-8-sig", errors="surrogateescape"))
    except OSError:
        return None
    if found is None:
        return None
    unusual = any(section in ("include", "includeif") for section, _, _ in found)
    for name in ("refstorage", "worktreeconfig"):
        unusual = unusual or ("extensions", "", name) in found
    return None if unusual else found


def standing(root: Path) -> Standing | None:
    """The branch, its commit and its upstream. None when Git has to be asked, also while no
    branch is checked out or nothing was committed yet."""
    folder = git_folder(root)
    if folder is None:
        return None
    try:
        text = (folder / "HEAD").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    if not text.startswith("ref: refs/heads/"):
        return None
    branch = text[5:].strip().removeprefix("refs/heads/")
    head, found = resolved(folder, f"refs/heads/{branch}"), settings(folder)
    if not head or found is None:
        return None

    def last(*key: str) -> str:
        values = found.get(key, ())
        return values[-1] if values else ""

    remote, merge = last("branch", branch, "remote"), last("branch", branch, "merge")
    if not remote and not merge:
        return Standing(folder, branch, head)
    url = last("remote", remote, "url") if remote else ""
    if not (remote and merge and url):
        return None
    tracking = _tracked(found.get(("remote", remote, "fetch"), ()), merge)
    if not tracking or not resolved(folder, tracking):
        return None
    return Standing(folder, branch, head, Upstream(remote, merge, tracking, url))


def _tracked(specs: tuple[str, ...], ref: str) -> str:
    """The name that a branch of the server gets here."""
    for spec in specs:
        source, sign, target = spec.removeprefix("+").partition(":")
        if not sign or spec.startswith("^"):
            continue
        if source == ref:
            return target
        before, star, after = source.partition("*")
        if star and ref.startswith(before) and ref.endswith(after) and target.count("*") == 1:
            return target.replace("*", ref[len(before) : len(ref) - len(after)])
    return ""
