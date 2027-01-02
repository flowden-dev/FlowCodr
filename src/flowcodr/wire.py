"""Asks a server for its branches over one connection that stays open.

`git ls-remote` starts three programs for every repository, one of them only to read the saved
sign-in. This module speaks the same protocol itself. It only reads names of refs, and it only
handles plain HTTPS addresses. For everything else it says `Unfit`, and then Git is asked.

A sign-in comes from `git credential fill`, stays in the memory and goes to no other server."""

from __future__ import annotations

import base64
import contextlib
import http.client
import logging
import os
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from . import cancel, gitfiles
from .git import Git, GitError

TIMEOUT = 30
MAX_ANSWER = 16 * 1024 * 1024
# open connections to one server
MOST = 4
# seconds a connection may rest before it is opened again, less than what servers allow
REST = 50.0
# seconds until a server that did not work like this is tried again
PAUSE = 1800.0
# seconds the settings of the user are trusted
MEMORY = 300.0
AGENT = "git/2.47.0 (FlowCodr)"
QUIET = {"GCM_INTERACTIVE": "never", "GIT_TERMINAL_PROMPT": "0", "SSH_ASKPASS_REQUIRE": "never"}
log = logging.getLogger("flowcodr")


class Unfit(Exception):
    """This address or server is left to Git."""


@dataclass(frozen=True)
class Address:
    host: str
    port: int
    path: str
    user: str = ""

    @classmethod
    def of(cls, url: str) -> Address:
        try:
            parts = urlsplit(url)
            port = parts.port or 443
        except ValueError as exc:
            raise Unfit("address") from exc
        if parts.scheme.casefold() != "https" or not parts.hostname or parts.query:
            raise Unfit("address")
        if parts.password:
            # a sign-in inside of the address is not touched here
            raise Unfit("password in the address")
        return cls(parts.hostname, port, parts.path.rstrip("/"), unquote(parts.username or ""))


@dataclass
class _Server:
    idle: list[tuple[http.client.HTTPSConnection, float]] = field(default_factory=list)
    lanes: threading.Semaphore = field(default_factory=lambda: threading.Semaphore(MOST))
    lock: threading.Lock = field(default_factory=threading.Lock)
    # the header to sign in with, by user name. Empty when there is none
    sign_in: dict[str, str] = field(default_factory=dict)
    # repositories everybody may read need none
    open_paths: set[str] = field(default_factory=set)
    moved: dict[str, str] = field(default_factory=dict)
    modern: bool | None = None
    unfit_until: float = 0.0


class _Kill:
    """What a cancelled job ends."""

    def __init__(self, connection):
        self.connection = connection

    def kill(self):
        with contextlib.suppress(OSError, AttributeError):
            self.connection.sock.shutdown(socket.SHUT_RDWR)


def packets(data: bytes):
    """The lines of an answer. An empty one stands for the marks between them."""
    at = 0
    while at + 4 <= len(data):
        try:
            size = int(data[at : at + 4], 16)
        except ValueError as exc:
            raise Unfit("answer") from exc
        if size < 4:
            yield b""
            at += 4
            continue
        if at + size > len(data):
            raise Unfit("answer")
        yield data[at + 4 : at + size].rstrip(b"\n")
        at += size


def _packet(text: str) -> bytes:
    data = text.encode()
    return f"{len(data) + 4:04x}".encode() + data


class Wire:
    """Shared by everything that asks servers. Safe to use from several threads."""

    def __init__(self, git: Git):
        self.git = git
        self._servers: dict[tuple[str, int], _Server] = {}
        self._lock = threading.Lock()
        self._rules: dict[str, str] | None = None
        self._read = 0.0
        # for tests, and for a proxy in the environment
        self.context: ssl.SSLContext | None = None

    # what the user set for Git

    def _settings(self) -> dict[str, str]:
        """The settings that hold for every repository. Read with one Git for all of them."""
        with self._lock:
            if self._rules is None or time.monotonic() - self._read > MEMORY:
                raw = self.git.run(None, "config", "--list", "-z", "--includes").stdout
                rows = raw.decode("utf-8", "surrogateescape").split("\0")
                self._rules = dict(row.partition("\n")[::2] for row in rows if row)
                self._read = time.monotonic()
            return self._rules

    def own_email(self, root) -> str:
        """What stands in the commits that the user makes in a repository."""
        folder = gitfiles.git_folder(Path(root))
        own = gitfiles.settings(folder) if folder is not None else None
        values = (own or {}).get(("user", "", "email"), ())
        return values[-1] if values else self._settings().get("user.email", "")

    def _check_settings(self):
        for name in self._settings():
            low = name.casefold()
            if low.startswith("http.") and low.rsplit(".", 1)[-1] not in _HARMLESS:
                raise Unfit(f"{name} is set")
            if low.startswith("url."):
                raise Unfit("addresses are replaced")

    def _proxy(self, host: str) -> tuple[str, int] | None:
        get = os.environ.get
        skipped = (get("no_proxy") or get("NO_PROXY") or "").split(",")
        names = [name.strip().lstrip(".").casefold() for name in skipped]
        if any(name and (host == name or host.endswith(f".{name}")) for name in names):
            return None
        chosen = get("https_proxy") or get("HTTPS_PROXY") or get("all_proxy") or get("ALL_PROXY")
        if not chosen:
            return None
        parts = urlsplit(chosen if "://" in chosen else f"http://{chosen}")
        if parts.scheme != "http" or parts.username or not parts.hostname:
            raise Unfit("proxy")
        return parts.hostname, parts.port or 80

    # connections

    def _server(self, address: Address) -> _Server:
        with self._lock:
            return self._servers.setdefault((address.host, address.port), _Server())

    def _connection(self, address: Address) -> http.client.HTTPSConnection:
        if self.context is None:
            self.context = ssl.create_default_context()
        proxy = self._proxy(address.host)
        place = proxy or (address.host, address.port)
        made = http.client.HTTPSConnection(*place, timeout=TIMEOUT, context=self.context)
        if proxy:
            made.set_tunnel(address.host, address.port)
        return made

    def _ask(self, server: _Server, address: Address, method: str, path: str, head, body=None):
        """One request. A connection the server closed meanwhile is opened again."""
        with server.lanes:
            for fresh in (False, True):
                connection = None
                with server.lock:
                    while server.idle and not fresh and connection is None:
                        connection, since = server.idle.pop()
                        if time.monotonic() - since > REST:
                            connection.close()
                            connection = None
                used = connection is not None
                connection = connection or self._connection(address)
                try:
                    with cancel.watch(_Kill(connection)):
                        cancel.check()
                        connection.request(method, path, body, head)
                        answer = connection.getresponse()
                        data = answer.read(MAX_ANSWER + 1)
                    cancel.check()
                except (http.client.HTTPException, OSError) as exc:
                    connection.close()
                    cancel.check()
                    if used:
                        continue
                    raise self._trouble(address, exc) from exc
                if len(data) > MAX_ANSWER:
                    connection.close()
                    raise Unfit("too many branches")
                if answer.will_close:
                    connection.close()
                else:
                    with server.lock:
                        server.idle.append((connection, time.monotonic()))
                return answer, data
        raise Unfit("connection")

    @staticmethod
    def _trouble(address: Address, exc: Exception) -> Exception:
        """The words Git has for the same problem, so the window explains it the same way."""
        if isinstance(exc, ssl.SSLError):
            return Unfit(f"certificate: {exc}")
        if isinstance(exc, socket.gaierror):
            return GitError(f"Could not resolve host: {address.host}")
        if isinstance(exc, TimeoutError):
            return GitError(f"Git timed out after {TIMEOUT} seconds.")
        if isinstance(exc, OSError):
            return GitError(f"Failed to connect to {address.host}: {exc}")
        return Unfit(str(exc))

    # signing in

    def _sign_in(self, server: _Server, address: Address) -> str:
        with server.lock:
            known = server.sign_in.get(address.user)
            if known is not None:
                return known
            # the others wait for the answer instead of starting the same program
            wanted = {"protocol": "https", "host": address.host}
            if address.port != 443:
                wanted["host"] += f":{address.port}"
            if address.user:
                wanted["username"] = address.user
            for name, value in self._settings().items():
                low = name.casefold()
                if low.startswith("credential.") and low.endswith(".usehttppath"):
                    if value.casefold() in ("true", "yes", "on", "1", ""):
                        raise Unfit("a sign-in for every repository")
            asked = "".join(f"{key}={value}\n" for key, value in wanted.items()) + "\n"
            result = self.git.run(
                None, "credential", "fill", data=asked.encode(), timeout=TIMEOUT, extra_env=QUIET
            )
            lines = result.stdout.decode("utf-8", "replace").splitlines()
            found = dict(line.partition("=")[::2] for line in lines)
            header = ""
            if not result.code and found.get("password") and not found.get("authtype"):
                pair = f"{found.get('username', '')}:{found['password']}".encode()
                header = f"Basic {base64.b64encode(pair).decode()}"
            server.sign_in[address.user] = header
            return header

    # questions

    def refs(self, url: str, *prefixes: str) -> dict[str, str]:
        """Branches and tags of a server by their name, with the commit each one is at."""
        address = Address.of(url)
        self._check_settings()
        server = self._server(address)
        if time.monotonic() < server.unfit_until:
            raise Unfit("server")
        try:
            return self._refs(server, address, prefixes)
        except Unfit as exc:
            log.info("Left to Git: %s: %s", address.host, exc)
            raise

    def _refs(self, server: _Server, address: Address, prefixes) -> dict[str, str]:
        path = server.moved.get(address.path, address.path)
        signed = False
        if path not in server.open_paths and server.sign_in.get(address.user):
            signed = True
        for _ in range(5):
            head = {"User-Agent": AGENT, "Git-Protocol": "version=2", "Accept": "*/*"}
            if signed:
                head["Authorization"] = self._sign_in(server, address)
            if server.modern:
                body = self._question(prefixes)
                head["Content-Type"] = "application/x-git-upload-pack-request"
                place = f"{quote(unquote(path))}/git-upload-pack"
                answer, data = self._ask(server, address, "POST", place, head, body)
            else:
                place = f"{quote(unquote(path))}/info/refs?service=git-upload-pack"
                answer, data = self._ask(server, address, "GET", place, head)
            status = answer.status
            if status == 401 and not signed:
                if not self._sign_in(server, address):
                    raise Unfit("no saved sign-in")
                signed = True
                continue
            if status in (301, 302, 307, 308):
                path = self._moved(server, address, answer.getheader("Location", ""))
                # only the first question may be moved
                continue
            if status != 200:
                if signed and status in (401, 403):
                    server.sign_in.pop(address.user, None)
                raise Unfit(f"status {status}")
            if not signed:
                server.open_paths.add(path)
            if server.modern:
                return self._listed(packets(data))
            kind = answer.getheader("Content-Type", "")
            if kind != "application/x-git-upload-pack-advertisement":
                server.unfit_until = time.monotonic() + PAUSE
                raise Unfit("no Git server of this kind")
            rows = list(packets(data))
            if any(row == b"version 2" for row in rows):
                server.modern = True
                continue
            return self._announced(rows, prefixes)
        raise Unfit("too many steps")

    @staticmethod
    def _question(prefixes) -> bytes:
        return b"".join(
            (
                _packet("command=ls-refs\n"),
                _packet("agent=git/2.47.0\n"),
                b"0001",
                *(_packet(f"ref-prefix {prefix}\n") for prefix in prefixes),
                b"0000",
            )
        )

    @staticmethod
    def _listed(rows) -> dict[str, str]:
        found = {}
        for row in rows:
            oid, _, rest = row.partition(b" ")
            if row.startswith(b"ERR "):
                raise Unfit("refused")
            if rest and len(oid) in (40, 64):
                found[os.fsdecode(rest.split(b" ")[0])] = oid.decode()
        return found

    @staticmethod
    def _announced(rows, prefixes) -> dict[str, str]:
        """The answer of an older server, which names everything it has."""
        found = {}
        for row in rows:
            oid, _, name = row.partition(b"\0")[0].partition(b" ")
            name = os.fsdecode(name)
            if len(oid) in (40, 64) and name.startswith(tuple(prefixes)) and "^{}" not in name:
                found[name] = oid.decode()
        return found

    def _moved(self, server: _Server, address: Address, target: str) -> str:
        """A repository that was renamed. Another server never gets the sign-in of this one."""
        place = target.partition("/info/refs")[0].partition("/git-upload-pack")[0]
        if place.startswith("/"):
            path = place
        else:
            fresh = Address.of(place)
            if (fresh.host, fresh.port) != (address.host, address.port):
                raise Unfit("moved to another server")
            path = fresh.path
        server.moved[address.path] = path.rstrip("/")
        return server.moved[address.path]

    def is_public(self, url: str) -> bool | None:
        """Whether everybody may read a repository. None when it could not be found out."""
        try:
            address = Address.of(url)
            self._check_settings()
            server = self._server(address)
            path = server.moved.get(address.path, address.path)
            for _ in range(3):
                place = f"{quote(unquote(path))}/info/refs?service=git-upload-pack"
                head = {"User-Agent": AGENT, "Git-Protocol": "version=2"}
                answer, _ = self._ask(server, address, "GET", place, head)
                if answer.status in (301, 302, 307, 308):
                    path = self._moved(server, address, answer.getheader("Location", ""))
                    continue
                if answer.status == 200:
                    server.open_paths.add(path)
                    return True
                return False if answer.status in (401, 404) else None
        except (Unfit, GitError) as exc:
            log.info("Visibility of %s: %s", url.rsplit("@", 1)[-1], exc)
        return None

    def close(self):
        with self._lock:
            servers, self._servers = list(self._servers.values()), {}
        for server in servers:
            with server.lock:
                for connection, _ in server.idle:
                    connection.close()
                server.idle.clear()
                server.sign_in.clear()


# settings that change nothing about who is asked and how
_HARMLESS = {"postbuffer", "lowspeedlimit", "lowspeedtime", "maxrequests", "minsessions"}
_HARMLESS |= {"version", "schannelcheckrevoke", "sslbackend", "emptyauth", "schannelusesslcainfo"}
_HARMLESS |= {"noepsv", "maxretries", "retryafter", "maxretrytime", "keepalivecount"}
_HARMLESS |= {"keepaliveidle", "keepaliveinterval", "sslversion"}
