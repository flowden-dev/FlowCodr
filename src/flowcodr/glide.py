"""Where to scroll for the next changes that are not on screen yet."""

from __future__ import annotations

from typing import NamedTuple

MOVED, WRAPPED, COMPLETE = "moved", "wrapped", "complete"


class View(NamedTuple):
    top: int
    # of the change to point out
    change: int
    state: str


def next_view(spans, top: int, room: int, direction: int, lead: int, repeat: int) -> View | None:
    """`spans` are the changes from their first to behind their last row, `top` and `room` the
    rows on screen. A long change is shown in several steps that share `repeat` rows. `lead` is
    how much unchanged code stays visible beside the change."""
    if not spans:
        return None
    room = max(1, room)
    bottom = top + room
    if spans[0][0] >= top and spans[-1][1] <= bottom:
        return View(top, 0 if direction > 0 else len(spans) - 1, COMPLETE)
    repeat, lead = min(repeat, room // 4), min(lead, room // 4)
    if direction > 0:
        for i, (start, end) in enumerate(spans):
            if end > bottom:
                # a change that fits on the screen is never cut
                whole = start - lead > top and (start >= bottom or end - start + lead <= room)
                return View(start - lead if whole else max(bottom - repeat, top + 1), i, MOVED)
        return start_over(spans, room, direction, lead)
    for i in range(len(spans) - 1, -1, -1):
        start, end = spans[i]
        if start < top:
            whole = end + lead < bottom and (end <= top or end - start + lead <= room)
            aim = end + lead if whole else top + repeat
            return View(max(0, min(aim - room, top - 1)), i, MOVED)
    return start_over(spans, room, direction, lead)


def start_over(spans, room: int, direction: int, lead: int) -> View:
    if direction > 0:
        return View(max(0, spans[0][0] - lead), 0, WRAPPED)
    return View(max(0, spans[-1][1] + lead - room), len(spans) - 1, WRAPPED)


def on_screen(spans, top: int, room: int) -> list[int]:
    """The changes that are completely visible."""
    return [i for i, (start, end) in enumerate(spans) if start >= top and end <= top + room]
