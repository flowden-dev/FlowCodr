"""Tells on the screen what happens in the repositories and builds while somebody does something
else. `Notifier` asks the servers at a steady pace, one repository after the other."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import desktop, icons, sounds
from .news import (
    BUILT,
    COMMITS,
    CRASHED,
    FAILED,
    FAVORITES,
    FOUND,
    HIDE,
    HOLD,
    KIND,
    MUTE,
    OWN,
    PATCHED,
    PROJECT,
    REMOTE,
    Ledger,
    News,
    Wishes,
    gathered,
)
from .storage import path_key
from .toast import Message, Toasts

# milliseconds that answers are collected, so that several repositories become one message
TOGETHER = 1200
# between two questions at least, and how often held messages are looked at
PACE, HELD = 1000, 5_000
SETTING, TIPS, MUTED = "notifications", "news_tips", "muted"
log = logging.getLogger("flowcodr")


def plural(number: int, noun: str) -> str:
    return f"{number:,} {noun}" if number == 1 else f"{number:,} {noun}s"


class Notifier(QObject):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.wishes = Wishes.load(host.store.get(SETTING, {}))
        self.ledger = Ledger(host.store.get(TIPS, {}))
        muted = host.store.get(MUTED, [])
        self._muted = {path_key(root): root for root in muted if isinstance(root, str)}
        self.toasts = Toasts(host)
        self._pending: list[News] = []
        self._soon = self._timer(TOGETHER, self._tell, single=True)
        self._poll = self._timer(PACE, self._ask_next)
        self._held = self._timer(HELD, self._tell)
        self._saving = self._timer(5000, self.save, single=True)
        self._dirty = False
        self.tray: QSystemTrayIcon | None = None
        self.use(self.wishes)

    def _timer(self, interval: int, slot, single: bool = False) -> QTimer:
        timer = QTimer(self)
        timer.setInterval(interval)
        timer.setSingleShot(single)
        timer.timeout.connect(slot)
        return timer

    # settings

    def use(self, wishes: Wishes):
        self.wishes = wishes
        self.toasts.side = wishes.side
        if not wishes.on:
            self._pending.clear()
            self.toasts.clear()
        self._set_pace()
        self._show_tray()

    def _set_pace(self):
        """Every repository has its turn once in the chosen time, and never all at the same time."""
        wanted = self.wishes.on and any(map(self.wishes.wants, REMOTE))
        if not wanted:
            self._poll.stop()
            return
        each = self.wishes.minutes * 60_000 // max(1, len(self.host.saved_repos()))
        self._poll.setInterval(max(PACE, min(15_000, each)))
        if not self._poll.isActive():
            self._poll.start()

    def repos_changed(self):
        self._set_pace()

    def about(self, root) -> bool:
        """Whether a repository may say something."""
        if path_key(root) in self._muted:
            return False
        scope, projects = self.wishes.scope, self.host.projects
        if scope == FAVORITES:
            return projects.is_favorite(root)
        if scope.startswith(PROJECT):
            number = scope.removeprefix(PROJECT)
            return number.isdigit() and int(number) in projects.ids(root)
        return True

    def is_muted(self, root) -> bool:
        return path_key(root) in self._muted

    def mute(self, roots, muted: bool):
        for root in roots:
            if muted:
                self._muted[path_key(root)] = str(root)
            else:
                self._muted.pop(path_key(root), None)
        kept = list(self._muted.values())
        self.host.save_later(lambda: self.host.store.set(MUTED, kept))

    def forget(self, roots):
        self.ledger.forget(roots)
        self._keep_soon()
        if any(map(self.is_muted, roots)):
            self.mute(roots, False)

    # asking

    def wants_everything(self, root) -> bool:
        """Whether the other branches and the tags of a server matter."""
        return any(self.wishes.wants(kind) for kind in ("branch", "tag")) and self.about(root)

    def _ask_next(self):
        """The repository whose last answer is the oldest."""
        host = self.host
        if host.engine is None or host.repos.busy():
            return
        oldest, longest = None, self.wishes.minutes * 60.0
        for root in host.saved_repos():
            age = host.update_age(root)
            age = float("inf") if age is None else age
            if age >= longest and self.about(root) and host.checks_updates(root):
                if not host.update_running(root):
                    oldest, longest = root, age
                    if age == float("inf"):
                        break
        if oldest is not None:
            host.look_for_updates(oldest, force=True)

    # hearing

    def heard(self, state):
        """An answer of a server, no matter who asked."""
        before = self.ledger.dump().get(path_key(state.root))
        news = self.ledger.heard(state)
        if state.tip and state.tip != before:
            self._keep_soon()
        for item in news:
            self.add(item)

    def add(self, item: News):
        if not self.wishes.wants(item.kind) or (item.root and not self.about(item.root)):
            return
        if self._on_screen(item):
            return
        self._pending.append(item)
        self._soon.start()

    def _in_front(self) -> bool:
        return self.host.isActiveWindow() and not self.host.isMinimized()

    def _on_screen(self, item: News) -> bool:
        """Somebody looks at the page that says the same."""
        if item.kind in REMOTE or not self._in_front():
            return False
        host = self.host
        if host.shows_patches() and (item.kind == PATCHED or host.overview is not None):
            return True
        shown = ""
        if host.shows_builds():
            shown = host.build_view.root
        elif (tab := host.shown_tab()) is not None:
            shown = tab.target()
        return bool(shown) and path_key(shown) == path_key(item.root)

    def build_finished(self, ticket, report):
        if report.stopped == "cancelled" or (ticket.order and ticket.order.commit):
            return
        name = Path(ticket.root).name
        if report.ok:
            words = report.summary
            self.add(News(BUILT, ticket.root, name, words))
            return
        errors = [problem for problem in report.problems if problem.kind == "error"]
        text = errors[0].text if errors else report.summary
        title = "Test failed" if ticket.test else "Build failed"
        self.add(News(FAILED, ticket.root, title, text, more=max(0, len(errors) - 1)))

    def program_crashed(self, running, report):
        """The program was in front, so nobody looks at this window."""
        text = report.problems[0].text if report.problems else ""
        self.add(News(CRASHED, running.root, report.title, text))

    def investigated(self, search):
        culprits = search.culprits
        text = culprits[0].subject if len(culprits) == 1 else search.note
        self.add(News(FOUND, search.root, "Commit found" if culprits else "Search over", text))

    def patches_finished(self, text: str, failed: bool):
        title = "Patch all stopped" if failed else "Patch all finished"
        self.add(News(PATCHED, "", title, text))

    # showing

    def _quietness(self) -> str:
        """How quiet it has to be right now."""
        wishes, in_front = self.wishes, self._in_front()
        gaming = not in_front and (desktop.screen_is_taken() or self._is_quiet_program())
        return wishes.quietness(in_front, gaming, desktop.video_is_playing())

    def _is_quiet_program(self) -> bool:
        programs = {name.casefold() for name in self.wishes.programs}
        return bool(programs) and desktop.front_program().casefold() in programs

    def _tell(self):
        if not self._pending:
            self._held.stop()
            return
        quietness = self._quietness()
        if quietness == HIDE:
            self._pending.clear()
            self._held.stop()
            return
        if quietness == HOLD:
            # shown after the game, all together
            self._held.start()
            return
        self._held.stop()
        news, self._pending = gathered(self._pending, self._name), []
        for item in news:
            self._show(item)
        sound = next((s for item in news if (s := self.wishes.sound_of(item.kind)) != "none"), "")
        if sound and self.wishes.sound and quietness != MUTE:
            sounds.play(sound, self.wishes.volume, self.wishes.file)

    def _name(self, root: str) -> str:
        return Path(root).name

    def message(self, item: News) -> Message:
        kind = KIND[item.kind]
        note = ""
        if item.more:
            noun = "error" if item.kind == FAILED else "commit"
            note = f"+{plural(item.more, noun)}"
        projects = self.host.projects.of(item.root) if item.root and not item.roots else ()
        named = item.root and not item.roots
        picture = self.host.avatars.picture(item.email, 72) if item.email else None
        pulls = item.kind in (COMMITS, OWN) and named and self.host.repos.can_pull(item.root)
        return Message(
            item.title,
            item.text,
            self._name(item.root) if named else "",
            projects[0].color if projects else "",
            note,
            kind.icon,
            "error" if item.kind == PATCHED and "stopped" in item.title else kind.tone,
            item.person,
            picture,
            "Pull" if pulls else "",
        )

    def _show(self, item: News):
        seconds = 0 if self.wishes.stays else self.wishes.seconds
        toast = self.toasts.show(self.message(item), seconds * 1000)
        toast.clicked.connect(lambda: self.open(item))
        toast.acted.connect(lambda: self.host.repos.pull([item.root]))

    def open(self, item: News):
        """What a click on a message leads to."""
        host = self.host
        host.bring_to_front()
        if item.roots:
            host.show_repos()
        elif item.kind in REMOTE:
            host.show_repo(item.root)
            if item.oid:
                host.repo_view.show_commit(item.root, item.oid)
        elif item.kind in (FAILED, BUILT):
            host.show_builds(item.root)
        elif item.kind == CRASHED:
            host.show_crash(item.root)
        elif item.kind == FOUND:
            host.show_investigator(item.root)

    def preview(self, wishes: Wishes, kind: str = COMMITS):
        """How it looks and sounds with settings that are not saved yet."""
        example = {
            COMMITS: News(
                COMMITS, "", "Mara Lind", "Keep the last value after a reset", "Mara Lind"
            ),
            FAILED: News(FAILED, "", "Build failed", "'limit': undeclared identifier"),
            CRASHED: News(CRASHED, "", "hub crashed", "Access violation reading 0x10 in Record"),
        }
        known = KIND[kind]
        item = example.get(kind) or News(kind, "", known.text, "This is how it looks")
        self.toasts.side = wishes.side
        message = replace(self.message(item), place="sensor-hub", note="+2 commits")
        if kind != COMMITS:
            message = replace(message, note="")
        self.toasts.show(message, (0 if wishes.stays else wishes.seconds) * 1000)
        self.toasts.side = self.wishes.side
        if wishes.sound:
            sounds.play(wishes.sound_of(kind), wishes.volume, wishes.file)

    # the notification area

    @property
    def stays(self) -> bool:
        """Whether closing the window leaves the program running."""
        return self.tray is not None

    def _show_tray(self):
        wanted = self.wishes.on and self.wishes.tray and QSystemTrayIcon.isSystemTrayAvailable()
        if wanted == (self.tray is not None):
            return
        if not wanted:
            self.tray.hide()
            self.tray.deleteLater()
            self.tray = None
            if not self.host.isVisible():
                self.host.bring_to_front()
            return
        self.tray = QSystemTrayIcon(self.host.windowIcon(), self)
        self.tray.setToolTip("FlowCodr")
        menu = QMenu(self.host)
        menu.addAction(icons.icon("eye"), "Open", self.host.bring_to_front)
        menu.addSeparator()
        menu.addAction(icons.icon("power"), "Quit", self.host.leave)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.show()

    def _tray_clicked(self, reason):
        reasons = QSystemTrayIcon.ActivationReason
        if reason in (reasons.Trigger, reasons.DoubleClick):
            self.host.bring_to_front()

    # keeping

    def _keep_soon(self):
        self._dirty = True
        if not self._saving.isActive():
            self._saving.start()

    def save(self):
        if self._dirty:
            self._dirty = False
            tips = self.ledger.dump()
            self.host.save_later(lambda: self.host.store.set(TIPS, tips))

    def close(self):
        for timer in (self._soon, self._poll, self._held, self._saving):
            timer.stop()
        self.save()
        self._pending.clear()
        self.toasts.clear()
        if self.tray is not None:
            self.tray.hide()
            self.tray = None
