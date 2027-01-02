"""Buttons and gestures that are needed less often: the folders in the settings, zooming a picture,
groups of repositories, and where a notification leads."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QFileDialog
from test_build_flow import RELEASE, opened, place  # noqa: F401
from test_code_tools import hub, window  # noqa: F401
from test_pictures import badge, load_pair, saved
from test_repository_view import settled, start, teams  # noqa: F401

from flowcodr import notifications
from flowcodr.dialogs import SettingsDialog
from flowcodr.news import News
from flowcodr.pictureview import Canvas

LEFT = Qt.MouseButton.LeftButton


# the settings


def test_programs_and_folders_are_chosen(qtbot, window, tmp_path, monkeypatch):  # noqa: F811
    dialog = SettingsDialog(window)
    qtbot.addWidget(dialog)
    answer = [""]
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (answer[0], ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: answer[0])
    before = dialog.values()
    actions = (
        dialog._choose_git,
        dialog._choose_msbuild,
        dialog._choose_copies,
        dialog._choose_editor,
    )
    for choose in actions:
        choose()
    assert dialog.values() == before, "closing the question changes nothing"
    dialog.editor.setCurrentIndex(dialog.editor.findData("vscode"))
    for number, choose in enumerate(actions):
        answer[0] = str(tmp_path / f"program{number}.exe")
        choose()
    assert dialog.git_path.text().endswith("program0.exe")
    assert dialog.msbuild.text().endswith("program1.exe")
    assert dialog.test_copies.text().endswith("program2.exe")
    assert "program3.exe" in str(dialog.values()["editor_paths"])


def test_test_copies_are_deleted(qtbot, window):  # noqa: F811
    copy = window.builds.copies / "1a2b3c4d" / "hub"
    copy.mkdir(parents=True)
    (copy / "a.bin").write_bytes(b"x" * 100)
    dialog = SettingsDialog(window, "Build")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._space_job is None and dialog.clear_copies.isEnabled())
    dialog.clear_copies.click()
    assert not dialog.clear_copies.isEnabled()
    qtbot.waitUntil(lambda: dialog._space_job is None, timeout=5000)
    assert not copy.exists() and not dialog.clear_copies.isEnabled()
    # the window of the settings may be closed while it counts
    dialog._measure()
    dialog.close()


# pictures


@pytest.fixture
def canvas(qtbot):
    made = Canvas()
    qtbot.addWidget(made)
    made.resize(400, 300)
    large = saved(badge(900), "PNG"), saved(badge(900, "#ff7088"), "PNG")
    pair = load_pair(*large, ("a.png",) * 2)
    made.show_sides(pair.before, pair.after)
    made.show()
    return made


def turn(widget, steps, x=100, y=100):
    here = QPointF(x, y)
    event = QWheelEvent(
        here,
        QPointF(widget.mapToGlobal(here.toPoint())),
        QPoint(),
        QPoint(0, 120 * steps),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_zooming_with_the_wheel_and_the_keys(qtbot, canvas):
    fits = canvas.scale()
    turn(canvas, 1)
    assert canvas.scale() > fits
    turn(canvas, 0)
    qtbot.keyClick(canvas, Qt.Key.Key_0)
    assert canvas.zoom is None and canvas.scale() == fits
    qtbot.keyClick(canvas, Qt.Key.Key_1)
    assert canvas.scale() == 1
    qtbot.keyClick(canvas, Qt.Key.Key_Minus)
    assert canvas.scale() < 1
    qtbot.keyClick(canvas, Qt.Key.Key_Plus)
    assert canvas.scale() == 1, "the real size is a stop on the way"
    qtbot.keyClick(canvas, Qt.Key.Key_A)
    qtbot.mouseDClick(canvas, LEFT, pos=QPoint(100, 100))
    assert canvas.zoom is None
    qtbot.mouseDClick(canvas, LEFT, pos=QPoint(100, 100))
    assert canvas.scale() == 1


def test_a_large_picture_is_moved_with_the_mouse(qtbot, canvas):
    from test_side_panel import QEvent, send

    canvas.zoom_to(1.0)
    canvas.grab()
    before = QPointF(canvas.offset)
    spot = canvas.mapToGlobal(QPoint(60, 60))
    send(canvas, QEvent.Type.MouseMove, spot, Qt.MouseButton.NoButton)
    assert canvas.cursor().shape() == Qt.CursorShape.OpenHandCursor
    send(canvas, QEvent.Type.MouseButtonPress, spot)
    send(canvas, QEvent.Type.MouseMove, spot + QPoint(40, 30))
    assert canvas.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    assert canvas.offset - before == QPointF(40, 30)
    send(canvas, QEvent.Type.MouseMove, spot + QPoint(4000, 3000))
    assert canvas.offset.x() < 1000, "a part of it always stays in sight"
    send(canvas, QEvent.Type.MouseButtonRelease, spot)


# groups of repositories


def test_the_menu_of_a_group(qtbot, start, teams, menus):  # noqa: F811
    opened_menus = menus("repopage", "scopes")
    teams[0].team_pushes({3: "x"})
    window = start(teams)  # noqa: F811
    settled(qtbot, window)
    view = window.repo_view
    view.sidebar.group = "none"
    view._arrange()
    key = next(key for key in view._sections if view._sections[key])
    qtbot.waitUntil(lambda: bool(view.pullable(view._sections[key])), timeout=20_000)
    view._show_section_menu(key, QPoint(0, 0))
    actions = {a.text(): a for a in opened_menus[0].actions() if a.text()}
    assert list(actions)[:3] == ["Pull 1 repository", "Check now", "Choose all"]
    actions["Choose all"].trigger()
    assert len(view.chosen) == 3
    actions["Pull 1 repository"].trigger()
    settled(qtbot, window)
    assert not view.pullable(view._sections[key])


# where a message leads


@pytest.mark.parametrize(
    ("item", "call"),
    [
        (News(notifications.COMMITS, "/a", "", "", oid="abc"), ["repo /a", "commit abc"]),
        (News(notifications.COMMITS, "/a", "", ""), ["repo /a"]),
        (News(notifications.FAILED, "/a", "", ""), ["builds /a"]),
        (News(notifications.CRASHED, "/a", "", ""), ["crash /a"]),
        (News(notifications.FOUND, "/a", "", ""), ["investigator /a"]),
        (News(notifications.COMMITS, "/a", "", "", roots=("/a", "/b")), ["repos"]),
    ],
)
def test_a_click_on_a_message(item, call):
    calls = []
    host = SimpleNamespace(
        bring_to_front=lambda: None,
        show_repos=lambda: calls.append("repos"),
        show_repo=lambda root: calls.append(f"repo {root}"),
        show_builds=lambda root: calls.append(f"builds {root}"),
        show_crash=lambda root: calls.append(f"crash {root}"),
        show_investigator=lambda root: calls.append(f"investigator {root}"),
        repo_view=SimpleNamespace(show_commit=lambda root, oid: calls.append(f"commit {oid}")),
    )
    notifications.Notifier.open(SimpleNamespace(host=host), item)
    assert calls == call


# the end of a patch while something else works


def test_closing_the_last_patch_waits_for_the_build(qtbot, place):  # noqa: F811
    """The window of a patch closes with it, but never ends a build that was wanted."""
    from test_build_flow import GOOD, SESSION, WAIT

    repo = place.repository("alpha")
    made = opened(qtbot, place, place.patch(repo, {SESSION: GOOD}))
    made.builds.save_setup(repo, RELEASE)
    made.builds.start(str(repo))
    qtbot.waitUntil(lambda: made.builds.running is not None, timeout=WAIT)
    made.finish()
    assert made.isVisible() and made.shows_builds() and not made.tab_count()
    qtbot.waitUntil(lambda: not made.isVisible(), timeout=WAIT)
    assert made.builds.report(repo).ok


def test_an_error_keeps_the_window_open(qtbot, place):  # noqa: F811
    from test_build_flow import BAD, GOOD, SESSION, WAIT

    repo = place.repository("alpha")
    made = opened(qtbot, place, place.patch(repo, {"about.md": "# other\n"}))
    made.builds.save_setup(repo, RELEASE)
    (repo / SESSION).write_text(BAD)
    made.builds.start(str(repo))
    qtbot.waitUntil(lambda: made.builds.running is not None, timeout=WAIT)
    made.finish()
    qtbot.waitUntil(lambda: made.builds.report(repo) is not None and made.idle(), timeout=WAIT)
    assert made.isVisible() and made.shows_builds() and made.build_view.root == str(repo)
    assert GOOD
