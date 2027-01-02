"""The commits of every repository between two starts, so that only Git's status is asked for those
where nothing happened. A file that is damaged or from another version is read again from Git."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from dataclasses import astuple
from pathlib import Path

from .commits import COMMITS, Commit, Look, Seen
from .storage import path_key

VERSION = 1


def _frozen(value):
    return tuple(map(_frozen, value)) if isinstance(value, list) else value


class Looks:
    def __init__(self, folder: Path):
        self.folder = folder

    def _place(self, root) -> Path:
        name = hashlib.sha256(path_key(root).encode("utf-8", "surrogateescape")).hexdigest()[:24]
        return self.folder / f"{name}.json"

    def read(self, root: str) -> Look | None:
        """What was known when it was read last. Its local changes are not part of it."""
        try:
            data = json.loads(self._place(root).read_text(encoding="utf-8"))
            if data["version"] != VERSION or data["root"] != str(root):
                return None
            commits = tuple(Commit(root, *_frozen(row)) for row in data["commits"])
            return Look(
                str(root),
                head=data["head"],
                tip=data["tip"],
                mark=_frozen(data["mark"]),
                commits=commits,
                more=data["more"],
                seen=Seen(tuple(data["tips"]), data["when"]),
            )
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def write(self, look: Look):
        if look.problem or look.count != COMMITS or not look.mark:
            return
        data = {
            "version": VERSION,
            "root": look.root,
            "head": look.head,
            "tip": look.tip,
            "mark": look.mark,
            "more": look.more,
            "tips": look.seen.tips,
            "when": look.seen.when,
            "commits": [astuple(commit)[1:] for commit in look.commits],
        }
        temporary = ""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(prefix=".looks-", dir=self.folder)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=True, separators=(",", ":"))
            os.replace(temporary, self._place(look.root))
        except OSError as exc:
            logging.getLogger("flowcodr").info("Commits of %s not kept: %s", look.root, exc)
            if temporary:
                Path(temporary).unlink(missing_ok=True)

    def forget(self, roots):
        for root in roots:
            try:
                self._place(root).unlink(missing_ok=True)
            except OSError:
                continue
