"""Small patches for the tests of the review."""

import difflib

from flowcodr.changed import Changed


def changed(before: str | None, after: str | None, path="src/hub.cpp", old="") -> Changed:
    """A file of a patch with its whole text on both sides, as it is after a check."""
    a, b = (before or "").splitlines(True), (after or "").splitlines(True)
    rows = list(difflib.unified_diff(a, b, "a", "b", n=3))[2:]
    raw = "".join(row if row.endswith("\n") else f"{row}\n" for row in rows).encode()
    return Changed(
        None if before is None else old or path,
        None if after is None else path,
        raw,
        before=None if before is None else before.encode(),
        after=None if after is None else after.encode(),
    )


def patch_only(change: Changed) -> Changed:
    """The same without the texts, as it is before a repository was found."""
    return Changed(change.old, change.new, change.raw)
