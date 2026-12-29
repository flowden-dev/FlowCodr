"""Which work of the open patches may run at the same time. No Qt and no Git in here."""

from __future__ import annotations

import os
from collections.abc import Iterable

from .storage import path_key

# patches behind the one in front that are checked at the same time. more would leave no
# processor time for the window
CHECK_LANES = max(3, min(4, (os.cpu_count() or 2) // 2))


def same_root(a, b) -> bool:
    return bool(a) and bool(b) and path_key(a) == path_key(b)


def has_check_lane(tab, tabs: Iterable, front) -> bool:
    """The patch in front is checked first, the others behind it a few at a time."""
    if tab is front:
        return True
    if front is not None and front.waits_for_check():
        return False
    running = sum(other.job_scope() is not None for other in tabs if other is not front)
    return running < CHECK_LANES


def may_start(tab, kind: str, root: str, tabs: Iterable, ending: Iterable = ()) -> bool:
    """Writes run alone per repository, so a push here does not hold up an apply elsewhere.
    Scans read every repository and wait for all writes. `ending` has the kind and repository
    of cancelled reads that are not over yet."""
    if kind == "local":
        return True
    if kind == "write" and any(
        scope == "scan" or same_root(place, root) for scope, place in ending
    ):
        return False
    return not any(_holds_up(other, tab, kind, root) for other in tabs if other is not tab)


def _holds_up(other, tab, kind: str, root: str) -> bool:
    if kind == "write" and other.looks_at(root):
        return True
    waits = kind in ("check", "write") or getattr(tab, "_doing", "")
    if waits and other.waits_before(tab) and same_root(other.target(), root):
        return True
    scope = other.job_scope()
    if scope is None or scope[0] == "local":
        return False
    other_kind, other_root = scope
    if kind == "write":
        if other_kind == "scan":
            return True
        same = not root or not other_root or same_root(other_root, root)
        return other_kind != "check" and same
    if other_kind != "write":
        return False
    return kind == "scan" or not root or same_root(other_root, root)
