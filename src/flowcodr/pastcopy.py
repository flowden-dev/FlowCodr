"""A working folder with an older commit, to find out when something broke.

The repository is only read. The folder has an index of its own, so neither the branch nor the
files of the user change, and Git writes only what is different between two commits. So a build
after another one compiles little."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from . import cancel
from .testcopy import CopyError, Mirror, folder_for

PAST = "past"
# nobody else watches this folder, and no program of the repository starts because of it
QUIET = ("-c", "core.hooksPath=", "-c", "core.sparseCheckout=false", "-c", "core.fsmonitor=false")
QUIET += ("-c", "advice.detachedHead=false", "-c", "core.longpaths=true")


def past_folder(base: Path, root: Path) -> Path:
    usual = folder_for(base, root)
    return usual.parent / PAST / usual.name


class PastCopy:
    def __init__(self, git, base: Path, root: Path):
        self.git = git
        self.root = root
        # also says when the folder for the copies is a bad one
        self.mirror = Mirror(git, base, root)
        self.folder = past_folder(base, root)

    def checkout(self, commit: str) -> Path:
        """Bring the folder to the state of a commit, with the ignored files that a build needs."""
        known = self._index(self.folder)
        if not known.is_file() and self.folder.exists():
            # left over from a search that was interrupted while it began
            remove_folder(self.folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        folder = self._git_folder(self.root)
        self._tree(folder, self.folder, commit)
        self._parts(folder, self.folder)
        for name, source in self.mirror.ignored().items():
            cancel.check()
            target = self.folder.joinpath(*name.split("/"))
            if not target.exists():
                self.mirror.put(source, target)
        return self.folder

    def _git_folder(self, root: Path) -> Path:
        found = self.git.run(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        return Path(found.require().stdout.decode("utf-8", "surrogateescape").strip())

    def _index(self, place: Path) -> Path:
        inside = place.relative_to(self.folder).as_posix().replace("/", "-")
        name = "index" if inside == "." else f"index-{inside}"
        return self.folder.parent / name

    def _env(self, folder: Path, place: Path) -> dict[str, str]:
        return {
            "GIT_DIR": str(folder),
            "GIT_WORK_TREE": str(place),
            "GIT_INDEX_FILE": str(self._index(place)),
        }

    def _tree(self, folder: Path, place: Path, commit: str):
        env = self._env(folder, place)
        answer = self.git.run(
            place, *QUIET, "read-tree", "--reset", "-u", commit, timeout=900, extra_env=env
        )
        if answer.code:
            # the index would not fit the files any more
            self._index(place).unlink(missing_ok=True)
            answer.require()

    def _parts(self, folder: Path, place: Path):
        """The submodules, as far as the repository has them on this computer."""
        env = self._env(folder, place)
        listing = self.git.run(place, *QUIET, "ls-files", "-s", "-z", extra_env=env).require()
        rows = listing.stdout.decode("utf-8", "surrogateescape").split("\0")
        links = [row.partition("\t") for row in rows if row.startswith("160000 ")]
        if not links:
            return
        names = self._names(place)
        for head, _, path in links:
            own = folder / "modules" / names.get(path, path)
            part = place.joinpath(*path.split("/"))
            if not own.is_dir() or not Path(os.path.normpath(part)).is_relative_to(self.folder):
                raise CopyError(f"The submodule {path} is not on this computer.")
            part.mkdir(parents=True, exist_ok=True)
            self._tree(own, part, head.split()[1])
            self._parts(own, part)

    def _names(self, place: Path) -> dict[str, str]:
        """The names of the submodules by their paths, which can be different."""
        listing = self.git.run(
            place, "config", "-f", str(place / ".gitmodules"), "-z", "--get-regexp", r"\.path$"
        )
        found = {}
        for row in listing.stdout.decode("utf-8", "surrogateescape").split("\0"):
            key, _, path = row.partition("\n")
            if path:
                found[path] = key.removeprefix("submodule.").removesuffix(".path")
        return found


def remove_folder(folder: Path):
    """Also with files that are only for reading, as Git makes them."""

    def again(function, path, _):
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        function(path)

    shutil.rmtree(folder, onerror=again)
