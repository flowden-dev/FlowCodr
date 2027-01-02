"""A second working folder where a patch is compiled before it touches the real one.

The copy stays between builds, so only changed files are copied and compiled again. The
repository itself is only read."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import stat
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import cancel
from .engine import FileState, is_link
from .patch import PatchError
from .solution import Solution, project_file
from .storage import path_key
from .util import atomic_write

MAX_IGNORED_FILE = 256 * 1024 * 1024
# files Git ignores but a compiler may need, such as a licensed library or generated code
_NEEDED = {
    ".h .hh .hpp .hxx .inl .inc .ipp .tpp .ixx .c .cc .cpp .cxx .asm .def .rc .rc2 .ico .bmp .cur",
    ".manifest .lib .a .dll .props .targets .natvis .idl .tlb .hlsl",
}
NEEDED = frozenset(suffix for group in _NEEDED for suffix in group.split())
_OUTPUTS = {"x64", "win32", "arm64", "debug", "release", "obj", "ipch", ".vs"}
_RESULTS = {"build", "bin", "out", "output", "dist"}
_DELIVERED = {"lib", "libs", "packages", "vcpkg_installed", "external"}
# other tools and their packages, which can be larger than everything else
_TOOLS = {".vs", "venv", "node_modules", "site-packages", "__pycache__", ".tox"}
_BINARY = (".lib", ".a", ".dll", ".tlb")
MANIFEST = "files.json"


class CopyError(PatchError):
    pass


@dataclass(frozen=True)
class TestCopy:
    root: Path
    copied: int
    removed: int


def folder_for(base: Path, root: Path) -> Path:
    """Short, because the compiler has trouble with long paths. The last part keeps its name."""
    key = hashlib.sha256(path_key(root).encode("utf-8")).hexdigest()[:8]
    return base / key / root.name


def leads_outside(root: Path, solution: Solution) -> str:
    """A path in the projects that a copy would miss or, worse, write to. Empty without one."""
    root = root.resolve()
    for project in solution.projects:
        if not (project.native or project.managed):
            continue
        folder = project.path.parent
        try:
            paths = project_file(project.path).outside_paths()
        except PatchError:
            continue
        for text in paths:
            place = text.strip().strip('"').replace("\\", "/")
            if re.match(r"^[A-Za-z]:/|^//", place):
                if not _inside(Path(place), root):
                    return text
                continue
            for name, base in (
                ("$(solutiondir)", solution.path.parent),
                ("$(projectdir)", folder),
                ("$(msbuildprojectdirectory)", folder),
                ("$(msbuildthisfiledirectory)", folder),
            ):
                if place.casefold().startswith(name):
                    place, start = place[len(name) :].lstrip("/"), base
                    break
            else:
                start = folder
                if place.startswith("$("):
                    continue
            if ".." in place.split("/") and not _inside(start.joinpath(*place.split("/")), root):
                return text
    return ""


def _inside(path: Path, root: Path) -> bool:
    try:
        return Path(os.path.normpath(path)).resolve().is_relative_to(root)
    except (OSError, ValueError):
        return False


def _wanted_ignored(path: str) -> bool:
    place = PurePosixPath(path)
    parts = [part.casefold() for part in place.parts[:-1]]
    if any(part in _TOOLS or part.startswith(".venv") for part in parts):
        return False
    # settings of a tool often lie beside the program they are for, such as app.dll.tool
    if place.stem.casefold().endswith((".exe", ".dll")):
        return True
    if place.suffix.casefold() not in NEEDED:
        return False
    kind = place.suffix.casefold()
    # an import library beside its object files is an output, one under lib is not
    outputs = _OUTPUTS | _RESULTS if kind in _BINARY else _OUTPUTS
    if any(part in outputs for part in parts):
        return kind in (*_BINARY, ".h", ".hpp", ".inc") and any(
            part in _DELIVERED for part in parts
        )
    return True


class Mirror:
    def __init__(self, git, base: Path, root: Path):
        self.git = git
        self.root = root
        if _inside(base, root.resolve()):
            # the copy would contain itself
            raise CopyError(
                "The folder for test copies is inside of the repository. Choose another one in "
                "Settings, Build."
            )
        self.folder = folder_for(base, root)
        self.manifest = self.folder.parent / MANIFEST

    def _names(self, *options: str) -> list[str]:
        listing = self.git.run(
            self.root, "ls-files", "-z", *options, timeout=120, max_output=64 * 1024 * 1024
        ).require()
        return [n for n in listing.stdout.decode("utf-8", "surrogateescape").split("\0") if n]

    def _sources(self) -> dict[str, os.stat_result]:
        """Every file a build may need, with its size and time."""
        names = self._names("--cached", "--others", "--exclude-standard")
        return self._facts(names) | self._ignored()

    def _ignored(self) -> dict[str, os.stat_result]:
        """Files that Git leaves out and a compiler still needs."""
        names = self._names("--others", "--ignored", "--exclude-standard")
        found = self._facts([name for name in names if _wanted_ignored(name)])
        return {name: info for name, info in found.items() if info.st_size <= MAX_IGNORED_FILE}

    def ignored(self) -> dict[str, Path]:
        return {name: self.root.joinpath(*name.split("/")) for name in self._ignored()}

    def _facts(self, names: list[str]) -> dict[str, os.stat_result]:
        found = {}
        for name in dict.fromkeys(names):
            cancel.check()
            try:
                info = self.root.joinpath(*name.split("/")).lstat()
            except (OSError, ValueError):
                continue
            if not is_link(info) and stat.S_ISREG(info.st_mode):
                found[name] = info
        return found

    def put(self, source: Path, target: Path) -> int:
        return self._copy(source, target)

    def _known(self) -> dict[str, list[int]]:
        try:
            data = json.loads(self.manifest.read_text(encoding="utf-8"))
            files = data["files"] if data.get("root") == path_key(self.root) else {}
            return files if isinstance(files, dict) else {}
        except (OSError, ValueError, KeyError, AttributeError):
            return {}

    def _target(self, name: str) -> Path:
        target = self.folder.joinpath(*name.split("/"))
        if not Path(os.path.normpath(target)).is_relative_to(self.folder):
            raise CopyError(f"Unsafe path: {name}")
        return target

    def refresh(self, patched: tuple[FileState, ...] = ()) -> TestCopy:
        """Bring the copy to the state of the working folder with the patch on top."""
        try:
            return self._refresh(patched)
        except (NotADirectoryError, IsADirectoryError, FileExistsError):
            # a folder has the name of an earlier file, or the other way round
            self.manifest.unlink(missing_ok=True)
            shutil.rmtree(self.folder)
            return self._refresh(patched)

    def _refresh(self, patched: tuple[FileState, ...]) -> TestCopy:
        sources, known = self._sources(), self._known()
        size = sum(info.st_size for name, info in sources.items() if name not in known)
        self.folder.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(self.folder).free
        if size * 1.2 + 512 * 1024 * 1024 > free:
            raise CopyError(f"Not enough space for the test copy in {self.folder.parent.parent}.")
        changes = {state.path: state for state in patched}
        record: dict[str, list[int]] = {}
        copied = removed = 0
        # without a manifest the next run compares everything again
        self.manifest.unlink(missing_ok=True)
        for name, info in sources.items():
            cancel.check()
            if name in changes:
                continue
            mark = [info.st_size, info.st_mtime_ns]
            target = self._target(name)
            if known.get(name) != mark or not target.is_file():
                copied += self._copy(self.root.joinpath(*name.split("/")), target)
            record[name] = mark
        for name, state in changes.items():
            target = self._target(name)
            if state.content is None:
                removed += self._remove(target)
            else:
                copied += self._write(target, state.content)
            # not the state of the working folder, so the next run looks at it again
            record[name] = [-1, -1]
        for name in known:
            if name not in record:
                removed += self._remove(self._target(name))
        text = json.dumps({"root": path_key(self.root), "used": time.time(), "files": record})
        atomic_write(self.manifest, text.encode("utf-8", "surrogateescape"))
        return TestCopy(self.folder, copied, removed)

    def _copy(self, source: Path, target: Path) -> int:
        try:
            return self._write(target, source.read_bytes())
        except FileNotFoundError:
            return 0

    @staticmethod
    def _write(target: Path, content: bytes) -> int:
        """Keeps a file that is the same, so the compiler does not take it for a new one. A
        changed one gets the time of now: an older time would hide it from the compiler."""
        try:
            if target.stat().st_size == len(content) and target.read_bytes() == content:
                return 0
        except OSError:
            pass
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_bytes(content)
        except PermissionError:
            target.chmod(stat.S_IWRITE | stat.S_IREAD)
            target.write_bytes(content)
        return 1

    @staticmethod
    def _remove(target: Path) -> int:
        try:
            target.unlink()
            return 1
        except FileNotFoundError:
            return 0
        except PermissionError:
            target.chmod(stat.S_IWRITE | stat.S_IREAD)
            target.unlink()
            return 1


def back(text: str, copy: Path, root: Path) -> str:
    """Output of a test build with the paths of the real folder."""
    spelled = re.escape(str(copy).replace("\\", "/")).replace("/", r"[\\/]+")
    real = str(root)
    return re.sub(rf"(?i){spelled}(?=[\\/\"'\s)]|$)", lambda _: real, text)


def used_space(base: Path) -> int:
    total = 0
    for folder, _, files in os.walk(base):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                continue
    return total


def clear(base: Path) -> None:
    """Delete all test copies. They are made again when they are needed."""

    def writable(function, path, _):
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            function(path)
        except OSError as exc:
            logging.getLogger("flowcodr").warning("Test copy: %s", exc)

    if base.is_dir():
        for entry in base.iterdir():
            # only folders this module made
            if entry.is_dir() and re.fullmatch("[0-9a-f]{8}", entry.name):
                shutil.rmtree(entry, onerror=writable)
