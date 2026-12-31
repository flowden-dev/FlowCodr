"""Pictures of people: where they come from, what is kept, and when nobody is asked."""

import os
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QImage

from flowcodr import avatars
from flowcodr.avatars import Avatars, address_for
from flowcodr.commits import WORK, Commit

REAL = avatars.load
PAGE = "https://github.com/flowden-dev/FlowCodr"


def png(color: str, side: int = 32) -> bytes:
    image = QImage(side, side, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


RED, BLUE, GRAY = "#ff0000", "#0000ff", "#808080"


def commit(email="mara@example.org", author="Mara", **facts) -> Commit:
    return Commit("/r", facts.pop("oid", "a" * 40), author, email, 0, 0, "s", **facts)


@pytest.fixture
def faces(qtbot, tmp_path, monkeypatch):
    found = Avatars(tmp_path / "people")
    found.asked = []
    found.answers = {}

    def load(address):
        found.asked.append(address)
        answer = found.answers.get(address, png(GRAY) if "/u/e?" in address else b"")
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(avatars, "load", load)
    yield found
    found.close()


def color_of(faces, email="mara@example.org"):
    picture = faces.picture(email, 40)
    return picture and picture.toImage().pixelColor(20, 20).name()


@pytest.mark.parametrize(
    "email, address",
    [
        ("Mara+x@Example.org", "https://avatars.githubusercontent.com/u/e?email=mara%2Bx%40example.org&s=128"),
        ("123+mara@users.noreply.github.com", "https://avatars.githubusercontent.com/u/123?s=128"),
        ("mara@users.noreply.github.com", "https://github.com/mara.png?size=128"),
        ("noreply@github.com", ""),
        ("mara@laptop", ""),
        ("", ""),
        ("../x@users.noreply.github.com", "https://avatars.githubusercontent.com/u/e?email=..%2Fx%40users.noreply.github.com&s=128"),
    ],
)  # fmt: skip
def test_where_a_picture_is(email, address):
    assert address_for(email) == address


def test_a_picture_arrives_and_is_kept(qtbot, faces, tmp_path):
    faces.answers[address_for("mara@example.org")] = png(RED)
    assert faces.picture("mara@example.org", 40) is None
    with qtbot.waitSignal(faces.arrived):
        faces.want(commit(), PAGE)
        faces.want(commit(), PAGE)
    assert color_of(faces) == RED and faces.picture("MARA@example.org", 40).width() == 40
    asked = len(faces.asked)
    faces.want(commit(), PAGE)
    qtbot.wait(50)
    assert len(faces.asked) == asked
    # the next start reads it from the disk
    again = Avatars(tmp_path / "people")
    with qtbot.waitSignal(again.arrived):
        again.want(commit(), PAGE)
    assert color_of(again) == RED and len(faces.asked) == asked
    again.close()


def test_an_old_picture_is_shown_while_a_new_one_is_asked_for(qtbot, faces, tmp_path):
    faces._keep("mara@example.org", png(RED))
    file = faces._file("mara@example.org")
    old = time.time() - avatars.KEPT - 60
    os.utime(file, (old, old))
    faces.answers[address_for("mara@example.org")] = png(BLUE)
    faces.want(commit(), PAGE)
    qtbot.waitUntil(lambda: color_of(faces) == BLUE)
    assert file.read_bytes() == png(BLUE)


def test_somebody_unknown_keeps_the_initials(qtbot, faces):
    # the answer is the one for an address nobody has
    faces.want(commit(), PAGE)
    qtbot.waitUntil(lambda: "mara@example.org" in faces._pictures)
    assert color_of(faces) is None
    # the owner of the repository is known by the name
    owner = f"https://github.com/flowden-dev.png?size={avatars.SIDE}"
    faces.answers[owner] = png(BLUE)
    faces.want(commit("me@example.org", "Flowden-Dev"), PAGE)
    qtbot.waitUntil(lambda: color_of(faces, "me@example.org") == BLUE)


def test_nobody_is_asked_without_a_reason(qtbot, faces):
    faces.want(commit(outgoing=True), PAGE)
    faces.want(commit(oid=WORK), PAGE)
    faces.want(commit(), "https://gitlab.com/a/b")
    faces.want(commit(), "")
    faces.switch(False)
    faces.want(commit(), PAGE)
    qtbot.wait(50)
    assert not faces.asked and faces._thread is None
    faces._pictures["mara@example.org"] = QImage(8, 8, QImage.Format.Format_RGB32)
    assert faces.picture("mara@example.org", 40) is None


def test_without_a_network_it_is_tried_again_later(qtbot, faces, monkeypatch):
    faces.answers[address_for("mara@example.org")] = OSError("offline")
    faces.want(commit(), PAGE)
    qtbot.waitUntil(lambda: faces._asked["mara@example.org"] < float("inf"))
    asked = len(faces.asked)
    faces.want(commit(), PAGE)
    assert len(faces.asked) == asked and not list(faces.folder.glob("*"))
    faces._asked["mara@example.org"] = 0
    faces.answers[address_for("mara@example.org")] = png(RED)
    faces.want(commit(), PAGE)
    qtbot.waitUntil(lambda: color_of(faces) == RED)


def test_a_broken_picture_is_none(qtbot, faces):
    faces.answers[address_for("mara@example.org")] = b"\x89PNG\r\nnothing"
    faces.want(commit(), PAGE)
    qtbot.waitUntil(lambda: "mara@example.org" in faces._pictures)
    assert color_of(faces) is None


class Server(BaseHTTPRequestHandler):
    def do_GET(self):
        code, kind, body = 200, "", b""
        if self.path == "/good":
            body = png(RED)
        elif self.path == "/page":
            body = b"<html>"
        elif self.path == "/huge":
            body = b"\x89PNG\r\n" + b"x" * (avatars.MAX_BYTES + 10)
        elif self.path == "/away":
            code, kind = 302, "https://example.org/x.png"
        elif self.path == "/busy":
            code = 503
        else:
            code = 404
        self.send_response(code)
        if kind:
            self.send_header("Location", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_what_is_taken_from_a_server(site):
    assert REAL(f"{site}/good") == png(RED)
    # a page, something large and nothing at all are no pictures
    assert REAL(f"{site}/page") == REAL(f"{site}/huge") == REAL(f"{site}/none") == b""
    with pytest.raises(OSError, match=r"Leads to example\.org"):
        REAL(f"{site}/away")
    with pytest.raises(urllib.error.HTTPError):
        REAL(f"{site}/busy")
