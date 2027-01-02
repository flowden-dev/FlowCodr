"""From the answer of a server to the message on the screen, and everything that keeps it quiet."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from conftest import run
from PySide6.QtWidgets import QSystemTrayIcon
from test_repository_view import settled, start, teams  # noqa: F401

from flowcodr import notifications, toast
from flowcodr.news import COMMITS, FAILED, HIDE, HOLD, KINDS, PATCHED, TAG, News, Wishes
from flowcodr.notifypage import NotifyPage

EVERYTHING = frozenset(kind.name for kind in KINDS)


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """Nothing is asked by the clock, and nobody waits for more news or a fade."""
    monkeypatch.setattr(notifications, "TOGETHER", 20)
    monkeypatch.setattr(notifications, "PACE", 3_600_000)
    monkeypatch.setattr(toast, "FADE", 0)


@pytest.fixture
def away(monkeypatch):
    """Another program is in front."""
    monkeypatch.setattr(notifications.Notifier, "_in_front", lambda self: False)


def push(team, name="news.txt", tag=""):
    (team.mate / name).write_text(name)
    run(team.mate, "add", ".")
    run(team.mate, "commit", "-qm", f"Add {name}")
    run(team.mate, "push", "-q")
    if tag:
        run(team.mate, "tag", tag)
        run(team.mate, "push", "-q", "--tags")


def ask(qtbot, window, root):
    window.look_for_updates(root, force=True)
    qtbot.waitUntil(lambda: not window.update_running(root), timeout=10_000)
    qtbot.waitUntil(lambda: not window.notifier._soon.isActive())


def shown(window):
    return [box.message for box in window.notifier.toasts.open]


def test_a_friend_pushes_something(qtbot, start, teams, no_sounds):  # noqa: F811
    window = start(teams)
    assert shown(window) == [], "the first look only remembers"
    push(teams[1], tag="v2")
    ask(qtbot, window, teams[1].repo)
    commit, tag = shown(window)
    assert (commit.title, commit.text, commit.place) == ("Mate Beta", "Add news.txt", "beta")
    assert commit.action == "Pull" and commit.person == "Mate Beta"
    assert (tag.title, tag.text, tag.place) == ("v2", "New tag", "beta")
    # one sound for what came together
    qtbot.waitUntil(lambda: bool(no_sounds))
    assert len(no_sounds) == 1
    ask(qtbot, window, teams[1].repo)
    assert len(shown(window)) == 2


def test_a_click_leads_to_the_commit(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    window.show_patches()
    push(teams[2])
    ask(qtbot, window, teams[2].repo)
    window.notifier.toasts.open[0].clicked.emit()
    settled(qtbot, window)
    view = window.repo_view
    assert window.shows_repos() and view.chosen == [str(teams[2].repo)]
    oid = run(teams[2].mate, "rev-parse", "HEAD").decode().strip()
    qtbot.waitUntil(lambda: view.commits.current() is not None, timeout=10_000)
    qtbot.waitUntil(lambda: view.commits.current().oid == oid, timeout=10_000)


def test_pull_from_the_message(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    push(teams[0])
    ask(qtbot, window, teams[0].repo)
    window.notifier.toasts.open[0].acted.emit()
    qtbot.waitUntil((teams[0].repo / "news.txt").exists, timeout=10_000)


def test_a_restart_does_not_tell_it_again(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    push(teams[0])
    ask(qtbot, window, teams[0].repo)
    store = window.store
    window.close()
    again = start(teams, store=store)
    assert shown(again) == []
    # what happened while it was closed is told after the start
    push(teams[0], "later.txt")
    ask(qtbot, again, teams[0].repo)
    assert [(m.text, m.note) for m in shown(again)] == [("Add later.txt", "")]


def news(root, kind=COMMITS, **more):
    return News(kind, str(root), "Mara", "Text", **more)


def tell(qtbot, window, *items):
    for item in items:
        window.notifier.add(item)
    qtbot.wait(60)
    return [message.text for message in shown(window)]


def test_what_keeps_it_quiet(qtbot, start, teams, away):  # noqa: F811
    window = start(teams)
    notifier, (a, b, _) = window.notifier, [team.repo for team in teams]
    notifier.use(replace(Wishes(), on=False))
    assert tell(qtbot, window, news(a)) == []
    notifier.use(replace(Wishes(), shown=frozenset({TAG})))
    assert tell(qtbot, window, news(a)) == []
    notifier.use(Wishes())
    notifier.mute([a], True)
    assert notifier.is_muted(a) and tell(qtbot, window, news(a)) == []
    window.projects.set_favorite([b], True)
    notifier.use(replace(Wishes(), scope="favorites"))
    notifier.mute([a], False)
    assert tell(qtbot, window, news(a)) == [] and len(tell(qtbot, window, news(b))) == 1
    number = window.projects.create("Tools", roots=[a]).id
    notifier.use(replace(Wishes(), scope=f"project:{number}"))
    assert notifier.about(a) and not notifier.about(b)
    notifier.use(replace(Wishes(), scope="project:gone"))
    assert not notifier.about(a)


def test_muting_lasts(qtbot, start, teams):  # noqa: F811
    window = start(teams)
    window.notifier.mute([teams[0].repo], True)
    store = window.store
    window.close()
    again = start(teams, store=store)
    assert again.notifier.is_muted(teams[0].repo) and not again.notifier.is_muted(teams[1].repo)
    again.forget_repos([teams[0].repo])
    assert not again.notifier.is_muted(teams[0].repo)


def test_during_a_game_it_waits(qtbot, start, teams, away, monkeypatch):  # noqa: F811
    playing = [True]
    monkeypatch.setattr("flowcodr.desktop.screen_is_taken", lambda: playing[0])
    window = start(teams)
    assert tell(qtbot, window, news(teams[0].repo)) == []
    playing[0] = False
    window.notifier._held.timeout.emit()
    assert [m.text for m in shown(window)] == ["Text"] and not window.notifier._held.isActive()


def test_while_the_window_is_in_front(qtbot, start, teams, monkeypatch):  # noqa: F811
    monkeypatch.setattr(notifications.Notifier, "_in_front", lambda self: True)
    window = start(teams)
    root = teams[0].repo
    assert tell(qtbot, window, news(root)) == ["Text"]
    # a build that ends on another page is news, and on its own page it is not
    window.notifier.toasts.clear()
    assert tell(qtbot, window, news(root, FAILED)) == ["Text"]
    window.notifier.toasts.clear()
    monkeypatch.setattr(window, "shows_builds", lambda: True)
    window.build_view.root = str(root)
    assert tell(qtbot, window, news(root, FAILED)) == []
    assert tell(qtbot, window, news(teams[1].repo, FAILED)) == ["Text"]
    window.notifier.toasts.clear()
    monkeypatch.setattr(window, "shows_patches", lambda: True)
    assert tell(qtbot, window, News(PATCHED, "", "Done", "Text")) == []
    window.notifier.use(Wishes(in_front=HIDE))
    assert tell(qtbot, window, news(root)) == []


@pytest.fixture
def computer(monkeypatch):
    """What Windows says about the other programs."""
    now = SimpleNamespace(full=False, video=False, program="editor.exe")
    monkeypatch.setattr("flowcodr.desktop.screen_is_taken", lambda: now.full)
    monkeypatch.setattr("flowcodr.desktop.video_is_playing", lambda: now.video)
    monkeypatch.setattr("flowcodr.desktop.front_program", lambda: now.program)
    return now


def test_a_video_keeps_the_sound_away(qtbot, start, teams, away, computer, no_sounds):  # noqa: F811
    window = start(teams)
    computer.video = True
    assert tell(qtbot, window, news(teams[0].repo)) == ["Text"]
    window.notifier.toasts.clear()
    window.notifier.use(Wishes(watching=HOLD))
    assert tell(qtbot, window, news(teams[0].repo)) == []
    computer.video = False
    window.notifier._held.timeout.emit()
    assert len(shown(window)) == 1
    qtbot.waitUntil(lambda: len(no_sounds) == 1)


def test_a_game_in_a_window_is_known_by_name(qtbot, start, teams, away, computer):  # noqa: F811
    window = start(teams)
    window.notifier.use(Wishes(programs=("Game.exe",)))
    computer.program = "game.EXE"
    assert tell(qtbot, window, news(teams[0].repo)) == []
    computer.program = "editor.exe"
    window.notifier._held.timeout.emit()
    assert len(shown(window)) == 1


def test_one_switch_for_all_sounds(qtbot, start, teams, away, computer, no_sounds):  # noqa: F811
    window = start(teams)
    window.notifier.use(Wishes(sound=False))
    assert tell(qtbot, window, news(teams[0].repo)) == ["Text"]
    window.notifier.preview(Wishes(sound=False))
    qtbot.wait(50)
    assert no_sounds == []


def test_running_programs_can_be_picked(qtbot, start, teams, menus, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QLabel

    window = start(teams)
    page = NotifyPage(window, QLabel)
    qtbot.addWidget(page)
    opened = menus("notifypage")
    monkeypatch.setattr("flowcodr.desktop.programs_with_windows", lambda: [])
    page._programs_menu()
    assert [a.text() for a in opened[0].actions()] == ["No programs"]
    running = lambda: ["game.exe", "player.exe"]  # noqa: E731
    monkeypatch.setattr("flowcodr.desktop.programs_with_windows", running)
    page.programs.setText('"C:\\Games\\Game.exe"; D:/x/other.exe;;')
    assert page.wishes().programs == ("Game.exe", "other.exe")
    page._programs_menu()
    game, player = opened[1].actions()
    assert game.isChecked() and not player.isChecked()
    player.trigger()
    game.trigger()
    assert page.wishes().programs == ("other.exe", "player.exe")
    page.sound.click()
    assert not page.volume.isEnabled() and not any(b.isEnabled() for b in page.sounds.values())
    page.sound.click()
    assert page.sounds[COMMITS].isEnabled() and not page.sounds["own"].isEnabled()


def test_builds(qtbot, start, teams, away):  # noqa: F811
    window = start(teams)
    notifier, root = window.notifier, str(teams[0].repo)
    notifier.use(replace(Wishes(), shown=EVERYTHING))
    error = SimpleNamespace(kind="error", text="'limit': undeclared")
    warning = SimpleNamespace(kind="warning", text="unused")
    for test, report in (
        (
            False,
            SimpleNamespace(ok=False, stopped="", problems=(warning, error, error), summary=""),
        ),
        (True, SimpleNamespace(ok=False, stopped="", problems=(), summary="2 failed")),
        (False, SimpleNamespace(ok=True, stopped="", problems=(), summary="12 s")),
        (False, SimpleNamespace(ok=False, stopped="cancelled", problems=(), summary="x")),
    ):
        notifier.build_finished(SimpleNamespace(root=root, test=test, order=None), report)
    notifier.patches_finished("3 applied", False)
    notifier.patches_finished("No space", True)
    notifier._tell()
    found = [notifier.message(news(root, FAILED, more=1)).note]
    assert found == ["+1 error"]
    texts = [(m.title, m.text, m.note) for m in shown(window)]
    assert texts == [
        ("Build failed", "'limit': undeclared", "+1 error"),
        ("Test failed", "2 failed", ""),
        ("alpha", "12 s", ""),
        ("Patch all finished", "3 applied", ""),
    ]
    assert len(notifier.toasts._waiting) == 1


def test_every_repository_has_its_turn(qtbot, start, teams, monkeypatch):  # noqa: F811
    """Evenly spread, the one that waited longest first, and none of it twice."""
    window = start(teams)
    notifier, ages, asked = window.notifier, {}, []
    roots = [str(team.repo) for team in teams]
    monkeypatch.setattr(window, "update_age", lambda root: ages.get(str(root)))
    monkeypatch.setattr(window, "look_for_updates", lambda root, **_: asked.append(str(root)))
    ages.update({roots[0]: 130.0, roots[1]: 500.0, roots[2]: 10.0})
    notifier._ask_next()
    ages[roots[2]] = None
    notifier._ask_next()
    notifier.mute(roots, True)
    notifier._ask_next()
    assert asked == [roots[1], roots[2]]
    monkeypatch.setattr(notifications, "PACE", 1000)
    for count, wanted in ((1, 15_000), (60, 2000), (500, 1000)):
        monkeypatch.setattr(window, "saved_repos", lambda n=count: ["x"] * n)
        notifier._set_pace()
        assert notifier._poll.interval() == wanted and notifier._poll.isActive()
    notifier.use(replace(Wishes(), shown=frozenset({FAILED})))
    assert not notifier._poll.isActive(), "only builds, so no server is asked"


def test_with_many_repositories_branches_and_tags_are_only_asked_when_wanted(start, teams):  # noqa: F811
    window = start(teams)
    root = teams[0].repo
    window.notifier.use(replace(Wishes(), shown=frozenset({COMMITS})))
    assert not window.notifier.wants_everything(root)
    window.notifier.use(replace(Wishes(), shown=frozenset({TAG})))
    assert window.notifier.wants_everything(root)


def test_the_page_returns_what_it_shows(qtbot, start, teams, no_sounds):  # noqa: F811
    from PySide6.QtWidgets import QLabel

    window = start(teams)
    wishes = replace(Wishes(), seconds=20, side="left", scope="project:77", volume=40)
    window.notifier.use(wishes)
    page = NotifyPage(window, QLabel)
    qtbot.addWidget(page)
    assert page.wishes() == wishes
    page.kinds[COMMITS].click()
    page.stays.click()
    page.volume.setValue(15)
    changed = page.wishes()
    assert COMMITS not in changed.shown and changed.stays and changed.volume == 15
    assert not page.sounds[COMMITS].isEnabled() and not page.seconds.isEnabled()
    box = page.sounds[FAILED]
    box.setCurrentIndex(box.findData("bell"))
    page._preview(FAILED)
    assert shown(window)[0].title == "Build failed"
    qtbot.waitUntil(lambda: len(no_sounds) == 1)
    page.on.click()
    assert not page.rest.isEnabled() and not page.wishes().on


def test_an_own_sound_needs_a_file(qtbot, start, teams, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QLabel

    window = start(teams)
    page = NotifyPage(window, QLabel)
    qtbot.addWidget(page)
    page.show()
    assert not page.file.isVisible()
    box = page.sounds[TAG]
    box.setCurrentIndex(box.findData("file"))
    box.activated.emit(box.currentIndex())
    assert page.file.isVisible()
    chosen = lambda *args, **more: ("C:/x.wav", "")  # noqa: E731
    monkeypatch.setattr("flowcodr.notifypage.QFileDialog.getOpenFileName", chosen)
    page.browse.click()
    assert page.wishes().file == "C:/x.wav"


@pytest.fixture
def tray(monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)


def test_closing_keeps_it_beside_the_clock(qtbot, start, teams, tray):  # noqa: F811
    window = start(teams)
    window.notifier.use(replace(Wishes(), tray=True))
    window.close()
    assert not window.isVisible() and window.notifier.tray is not None
    # it still hears what happens
    push(teams[0])
    ask(qtbot, window, teams[0].repo)
    assert [m.text for m in shown(window)] == ["Add news.txt"]
    window.notifier._tray_clicked(QSystemTrayIcon.ActivationReason.Trigger)
    settled(qtbot, window)
    assert window.isVisible() and window.shows_repos()
    window.leave()
    assert not window.isVisible() and window.notifier.tray is None


def test_turning_it_off_brings_the_window_back(qtbot, start, teams, tray):  # noqa: F811
    window = start(teams)
    window.notifier.use(replace(Wishes(), tray=True))
    window.close()
    window.notifier.use(Wishes())
    assert window.isVisible() and not window.notifier.stays
    window.close()
    assert not window.isVisible()


def test_windows_shuts_down(qtbot, start, teams, tray):  # noqa: F811
    """A program that only hides then would stop the shutdown."""
    window = start(teams)
    window.notifier.use(replace(Wishes(), tray=True))
    window._session_ends()
    assert window.close() and window.notifier.tray is None
