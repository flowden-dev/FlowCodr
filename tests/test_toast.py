"""The small windows at the edge of the screen: where they are, how long, what a click does."""

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QFontMetrics
from PySide6.QtWidgets import QApplication

from flowcodr import toast
from flowcodr.toast import GAP, MARGIN, MOST, SHADOW, Message, Toasts


@pytest.fixture
def toasts(qtbot, monkeypatch):
    monkeypatch.setattr(toast, "FADE", 0)
    found = Toasts()
    yield found
    found.clear()


def seen(box):
    """The visible part, without the soft edge around it."""
    return box.geometry().adjusted(SHADOW, SHADOW, -SHADOW, -SHADOW)


def say(toasts, text="Keep the last value", time=0, **more):
    return toasts.show(Message("Mara", text, **more), time)


def test_it_never_takes_the_keyboard(toasts):
    flags = say(toasts).windowFlags()
    assert flags & Qt.WindowType.WindowDoesNotAcceptFocus
    assert flags & Qt.WindowType.WindowStaysOnTopHint
    assert not toasts.open[0].testAttribute(Qt.WidgetAttribute.WA_QuitOnClose)


@pytest.mark.parametrize("side", ("left", "right"))
def test_they_stand_above_each_other_at_the_edge(toasts, side):
    toasts.side = side
    older, newer = say(toasts), say(toasts, "x " * 80, place="sensor-hub")
    room = QApplication.primaryScreen().availableGeometry()
    assert room.bottom() - seen(newer).bottom() == MARGIN
    assert seen(newer).top() - seen(older).bottom() - 1 == GAP
    for box in (older, newer):
        gap = seen(box).left() - room.left() if side == "left" else room.right() - seen(box).right()
        assert gap == MARGIN


def test_only_a_few_at_once(toasts, qtbot):
    boxes = [say(toasts, str(i)) for i in range(MOST + 2)]
    assert len(toasts.open) == MOST and not boxes[-1].isVisible()
    boxes[0].leave()
    qtbot.waitUntil(lambda: boxes[MOST].isVisible())
    assert toasts.open == boxes[1 : MOST + 1]


def test_it_goes_away_by_itself_but_not_under_the_mouse(toasts, qtbot, monkeypatch):
    monkeypatch.setattr(toast, "AFTER_MOUSE", 30)
    read, left = say(toasts, time=80), say(toasts, time=80)
    point = QPointF(5, 5)
    QApplication.sendEvent(read, QEnterEvent(point, point, point))
    qtbot.waitUntil(lambda: toasts.open == [read])
    qtbot.wait(120)
    assert toasts.open == [read]
    QApplication.sendEvent(read, QEvent(QEvent.Type.Leave))
    qtbot.waitUntil(lambda: not toasts.open)
    assert left is not read


def test_it_stays_when_asked_to(toasts, qtbot):
    box = say(toasts, time=0)
    qtbot.wait(150)
    assert toasts.open == [box] and not box._timer.isActive()


@pytest.mark.parametrize(
    ("where", "button", "wanted"),
    (
        ("middle", Qt.MouseButton.LeftButton, ["clicked"]),
        ("middle", Qt.MouseButton.RightButton, []),
        ("close", Qt.MouseButton.LeftButton, []),
        ("action", Qt.MouseButton.LeftButton, ["acted"]),
    ),
)
def test_a_click(toasts, qtbot, where, button, wanted):
    box, heard = say(toasts, action="Pull"), []
    box.clicked.connect(lambda: heard.append("clicked"))
    box.acted.connect(lambda: heard.append("acted"))
    places = {
        "middle": QPoint(120, 40),
        "close": box._close_area().center(),
        "action": box._action_area().center(),
    }
    qtbot.mouseMove(box, places[where])
    qtbot.mouseClick(box, button, pos=places[where])
    qtbot.waitUntil(lambda: not toasts.open)
    assert heard == wanted


def test_a_click_beside_it_does_nothing(toasts, qtbot):
    box = say(toasts)
    qtbot.mouseClick(box, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    assert toasts.open == [box] and not box._leaving


def test_long_text_is_cut_and_short_text_needs_one_line(toasts):
    short, long = say(toasts), say(toasts, "Keep the last value after a reset and " * 6)
    assert short.height() < long.height()
    metrics = QFontMetrics(long._fonts()[1])
    lines = long._lines(metrics, long._text_width())
    assert len(lines) == 2 and lines[1].endswith("…")
    assert len(long._lines(metrics, 10)) >= 1


def test_every_kind_can_be_drawn(toasts, qtbot):
    """With a picture, a name without one, an icon, a place, a note and a button."""
    from PySide6.QtGui import QPixmap

    picture = QPixmap(72, 72)
    picture.fill(Qt.GlobalColor.red)
    for more in (
        {"person": "Mara", "picture": picture, "place": "hub", "color": "#3fdcf5", "note": "+2"},
        {"person": "Mara", "action": "Pull"},
        {"icon": "x-circle", "tone": "error", "place": "x" * 90},
    ):
        box = say(toasts, "word" * 40, **more)
        assert not box.grab().isNull()
        assert box.accessibleName().startswith("Mara: ")
