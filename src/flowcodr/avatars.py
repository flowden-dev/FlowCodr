"""The pictures of people on GitHub, for the commits of repositories that are there.

They come from the server GitHub shows them with, which needs no account and has no limit for
an hour. Only the address in a commit is sent, and GitHub knows it from the commit already."""

from __future__ import annotations

import hashlib
import logging
import queue
import re
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap

from .commits import WORK, Commit
from .util import atomic_write

SITE = "https://github.com/"
SERVER = "https://avatars.githubusercontent.com"
HOSTS = ("github.com", "avatars.githubusercontent.com")
# pixels, enough for the large one beside a commit on a sharp screen
SIDE = 128
MAX_BYTES = 512 * 1024
TIMEOUT = 10
# seconds until a picture is asked for again, one that nobody has, and after a failure
KEPT, NONE_KEPT, PAUSE = 7 * 86400, 86400, 300
# nobody has this address, so it shows what GitHub answers for somebody unknown
NOBODY = "nobody@flowcodr.invalid"
_NOREPLY = re.compile(r"(?:(\d+)\+)?([\w\[\].-]+)@users\.noreply\.github\.com$", re.IGNORECASE)
_KINDS = (b"\x89PNG\r\n", b"\xff\xd8\xff", b"GIF8", b"RIFF")
log = logging.getLogger("flowcodr")


def on_github(page: str) -> bool:
    return page.startswith(SITE)


def address_for(email: str) -> str:
    """Where the picture for the address of a commit is, or nothing."""
    email = email.strip().strip("<>").casefold()
    name, _, host = email.rpartition("@")
    if not name or "." not in host or email == "noreply@github.com":
        return ""
    known = _NOREPLY.match(email)
    if known is None:
        return f"{SERVER}/u/e?email={quote(email, safe='')}&s={SIDE}"
    if known[1]:
        return f"{SERVER}/u/{known[1]}?s={SIDE}"
    return f"{SITE}{quote(known[2], safe='')}.png?size={SIDE}"


def load(address: str) -> bytes:
    """Read a picture. Empty when there is none."""
    import urllib.error
    import urllib.request

    class Redirects(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, stream, code, message, headers, target):
            place = urlsplit(target)
            if place.scheme != "https" or place.hostname not in HOSTS:
                raise OSError(f"Leads to {place.hostname}")
            return super().redirect_request(request, stream, code, message, headers, target)

    request = urllib.request.Request(address, headers={"User-Agent": "FlowCodr"})
    try:
        with urllib.request.build_opener(Redirects).open(request, timeout=TIMEOUT) as answer:
            data = answer.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            return b""
        raise
    return data if len(data) <= MAX_BYTES and data.startswith(_KINDS) else b""


class Avatars(QObject):
    # there are more pictures than before
    arrived = Signal()
    _loaded = Signal(str, object)

    def __init__(self, folder: Path, parent=None):
        super().__init__(parent)
        self.folder = folder
        self.on = True
        self._pictures: dict[str, QImage | None] = {}
        self._drawn: dict[tuple[str, int], QPixmap] = {}
        self._asked: dict[str, float] = {}
        self._nobody: str | None = None
        self._orders: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._closed = False
        self._loaded.connect(self._take, Qt.ConnectionType.QueuedConnection)
        # a list is painted once for several pictures
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(80)
        self._soon.timeout.connect(self.arrived)

    def picture(self, email: str, side: int) -> QPixmap | None:
        """The picture in pixels of the screen, if it is there. Never waits for anything."""
        if not self.on:
            return None
        key = email.casefold()
        image = self._pictures.get(key)
        if image is None:
            return None
        drawn = self._drawn.get((key, side))
        if drawn is None:
            drawn = self._drawn[key, side] = QPixmap.fromImage(
                image.scaled(
                    side,
                    side,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        return drawn

    def want(self, commit: Commit, page: str):
        """Ask for the picture behind a commit. One that is not pushed yet is nobody's business."""
        if not self.on or commit.outgoing or commit.oid == WORK or not on_github(page):
            return
        key = commit.email.casefold()
        now = time.monotonic()
        if key in self._asked and now < self._asked[key]:
            return
        # not again in this session, unless it fails
        self._asked[key] = float("inf")
        owner = page.removeprefix(SITE).split("/")[0]
        same = owner.casefold() == commit.author.casefold()
        places = [address_for(key), f"{SITE}{quote(owner)}.png?size={SIDE}" if same else ""]
        places = [place for place in places if place]
        if places:
            self._orders.put((key, places))
            self._start()

    def _start(self):
        # a download cannot be stopped, and nothing has to wait for one when the window closes
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="pictures", daemon=True)
                self._thread.start()

    def _work(self):
        while not self._closed:
            try:
                key, places = self._orders.get(timeout=2)
            except queue.Empty:
                with self._lock:
                    if self._orders.empty():
                        self._thread = None
                        return
                continue
            try:
                kept, fresh = self._read(key)
                if kept is not None:
                    self._tell(key, kept)
                if not fresh:
                    found = self._find(places)
                    self._keep(key, found)
                    if found != kept:
                        self._tell(key, found)
            except Exception as exc:
                log.info("Picture: %s", exc)
                self._tell(key, exc)

    def _tell(self, key: str, found):
        if not self._closed:
            self._loaded.emit(key, found)

    def _find(self, places: list[str]) -> bytes:
        for place in places:
            data = load(place)
            if data and "/u/e?" in place and _digest(data) == self._unknown():
                continue
            if data:
                return data
        return b""

    def _unknown(self) -> str:
        """The answer for an address that belongs to nobody."""
        if self._nobody is None:
            self._nobody = _digest(load(address_for(NOBODY)))
        return self._nobody

    # on the disk

    def _file(self, key: str) -> Path:
        return self.folder / f"{_digest(key.encode())[:32]}.img"

    def _read(self, key: str) -> tuple[bytes | None, bool]:
        """A picture from an earlier day, and whether it is young enough."""
        try:
            file = self._file(key)
            age = time.time() - file.stat().st_mtime
            data = file.read_bytes()
        except OSError:
            return None, False
        return data, 0 <= age < (KEPT if data else NONE_KEPT)

    def _keep(self, key: str, data: bytes):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            atomic_write(self._file(key), data)
        except OSError as exc:
            log.info("Picture not saved: %s", exc)

    # in the window

    def _take(self, key: str, found):
        if isinstance(found, Exception):
            self._asked[key] = time.monotonic() + PAUSE
            return
        image = QImage.fromData(found) if found else QImage()
        for known in [known for known in self._drawn if known[0] == key]:
            del self._drawn[known]
        self._pictures[key] = None if image.isNull() else image
        self._soon.start()

    def switch(self, on: bool):
        if on != self.on:
            self.on = on
            self.arrived.emit()

    def close(self):
        self._closed = True
        self._soon.stop()


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
