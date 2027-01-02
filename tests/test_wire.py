"""Asking servers over one connection: what it answers, who gets the sign-in, when Git takes over."""

import http.client
import socket
import ssl

import pytest
from git_server import OID, OTHER, USER, WORD, GitServer

from flowcodr import cancel, wire
from flowcodr.git import GitError, Result
from flowcodr.wire import Address, Unfit, Wire, packets

SITE = "https://git.example.invalid"


class FakeGit:
    """Knows the settings of the user and the saved sign-ins."""

    def __init__(self):
        self.settings = {"user.email": "ada@example.invalid"}
        self.signs_in = True
        self.calls: list[tuple[str, ...]] = []
        self.asked = []

    def run(self, cwd, *args, data=None, **options):
        self.calls.append(args)
        if args[0] == "config":
            return Result(0, "\0".join(f"{k}\n{v}" for k, v in self.settings.items()).encode(), b"")
        assert args == ("credential", "fill")
        self.asked.append(data.decode())
        if not self.signs_in:
            return Result(128, b"", b"terminal prompts disabled")
        return Result(0, f"username={USER}\npassword={WORD}\n".encode(), b"")


@pytest.fixture
def server():
    made = GitServer()
    yield made
    made.close()


@pytest.fixture
def git():
    return FakeGit()


@pytest.fixture
def line(server, git, monkeypatch):
    """A wire whose connections lead to the small server, whatever host they ask for."""
    hosts = []

    def connection(self, address):
        hosts.append(address.host)
        return http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)

    monkeypatch.setattr(Wire, "_connection", connection)
    found = Wire(git)
    found.hosts = hosts
    yield found
    found.close()


def test_many_repositories_need_one_connection_and_one_program(line, server, git):
    for number in range(20):
        assert line.refs(f"{SITE}/team/r{number}.git", "refs/heads/main") == {
            "refs/heads/main": OID
        }
    assert server.connections == 1
    # only the settings, and those once for all of them
    assert git.calls == [("config", "--list", "-z", "--includes")]
    # the first question finds out what the server can do, the others go straight to the point
    assert [method for method, _, _ in server.asked] == ["GET", *["POST"] * 20]


def test_everything_a_server_has(line):
    found = line.refs(f"{SITE}/a", "refs/heads/", "refs/tags/")
    assert found == {"refs/heads/main": OID, "refs/heads/side": OTHER, "refs/tags/v1": OID}


def test_an_older_server(line, server):
    server.modern = False
    assert line.refs(f"{SITE}/a", "refs/heads/") == {
        "refs/heads/main": OID,
        "refs/heads/side": OTHER,
    }
    assert line.refs(f"{SITE}/a", "refs/tags/") == {"refs/tags/v1": OID}
    assert {method for method, _, _ in server.asked} == {"GET"}


def test_a_private_repository_gets_the_saved_sign_in(line, server, git):
    server.private = {"/team/secret", "/team/more"}
    assert line.refs(f"{SITE}/team/secret", "refs/heads/main")
    assert line.refs(f"{SITE}/team/more", "refs/heads/main")
    assert git.asked == ["protocol=https\nhost=git.example.invalid\n\n"]
    # a public one is asked without it
    before = len(server.asked)
    assert line.refs(f"{SITE}/open/one", "refs/heads/main")
    assert line.is_public(f"{SITE}/open/one") is True
    assert line.is_public(f"{SITE}/team/secret") is False
    assert not server.asked[-1][2] and len(server.asked) > before


def test_the_name_in_the_address_chooses_the_account(line, server, git):
    server.private = {"/a"}
    assert line.refs("https://ada%40work@git.example.invalid:8443/a", "refs/heads/main")
    assert git.asked == ["protocol=https\nhost=git.example.invalid:8443\nusername=ada@work\n\n"]


def test_without_a_sign_in_git_is_asked(line, server, git):
    server.private = {"/a"}
    git.signs_in = False
    for _ in range(2):
        with pytest.raises(Unfit):
            line.refs(f"{SITE}/a", "refs/heads/main")
    # the program for it is not started again and again
    assert len(git.asked) == 1


def test_a_sign_in_that_does_not_fit_any_more(line, server, git, monkeypatch):
    server.private = {"/a"}
    monkeypatch.setattr("test_wire.WORD", "changed")
    with pytest.raises(Unfit):
        line.refs(f"{SITE}/a", "refs/heads/main")
    monkeypatch.undo()
    assert len(git.asked) == 1


def test_a_repository_that_was_renamed(line, server):
    server.moved = {"/old": "/new"}
    assert line.refs(f"{SITE}/old", "refs/heads/main") == {"refs/heads/main": OID}
    server.asked.clear()
    assert line.refs(f"{SITE}/old", "refs/heads/main")
    assert all("/old" not in path for _, path, _ in server.asked)


def test_the_sign_in_never_goes_to_another_server(line, server, git):
    server.private = {"/a"}
    assert line.refs(f"{SITE}/a", "refs/heads/main")
    server.private.clear()
    server.moved = {"/a": "https://elsewhere.invalid/a"}
    with pytest.raises(Unfit):
        line.refs(f"{SITE}/a", "refs/heads/main")
    assert set(line.hosts) == {"git.example.invalid"}


def test_a_connection_that_was_closed_meanwhile(line, server):
    server.close_after = 2
    for _ in range(6):
        assert line.refs(f"{SITE}/a", "refs/heads/main")
    assert 2 <= server.connections <= 6


def test_a_connection_that_rested_too_long_is_not_used_again(line, server, monkeypatch):
    assert line.refs(f"{SITE}/a", "refs/heads/main")
    monkeypatch.setattr(wire, "REST", -1.0)
    assert line.refs(f"{SITE}/a", "refs/heads/main")
    assert server.connections == 2


@pytest.mark.parametrize("status", (403, 404, 500))
def test_an_answer_git_has_to_explain(line, server, status):
    server.status = status
    with pytest.raises(Unfit):
        line.refs(f"{SITE}/a", "refs/heads/main")


def test_a_page_instead_of_a_repository(line, server):
    server.kind = "text/html"
    with pytest.raises(Unfit):
        line.refs(f"{SITE}/a", "refs/heads/main")
    server.asked.clear()
    # it is not asked like this again for a while
    with pytest.raises(Unfit):
        line.refs(f"{SITE}/b", "refs/heads/main")
    assert not server.asked


def test_nonsense_and_too_much(line, server, monkeypatch):
    server.garbage = b"zzzz"
    with pytest.raises(Unfit):
        line.refs(f"{SITE}/a", "refs/heads/main")
    server.garbage = b""
    monkeypatch.setattr(wire, "MAX_ANSWER", 10)
    with pytest.raises(Unfit):
        line.refs(f"{SITE}/a", "refs/heads/main")
    assert list(packets(b"0009done\n0000")) == [b"done", b""]
    with pytest.raises(Unfit):
        list(packets(b"00ffshort"))


@pytest.mark.parametrize(
    "url",
    (
        "git@github.com:a/b.git",
        "ssh://git@host/a",
        "http://host/a",
        "file:///a/b",
        "C:\\folder\\repo",
        "https://user:" + "word" + "@host/a",
        "https://host/a?x=1",
        "https://host:port/a",
        "https:///a",
    ),
)
def test_other_addresses_are_left_to_git(line, url):
    with pytest.raises(Unfit):
        line.refs(url, "refs/heads/main")
    assert not line.hosts and line.is_public(url) is None


def test_addresses():
    assert Address.of("HTTPS://Host.example/a b/c.git/") == Address(
        "host.example", 443, "/a b/c.git"
    )


@pytest.mark.parametrize(
    "name",
    ("http.proxy", "http.https://x.invalid.extraheader", "http.sslVerify", "url.a.insteadOf"),
)
def test_settings_that_change_the_way_are_left_to_git(line, git, name):
    git.settings[name] = "x"
    with pytest.raises(Unfit):
        line.refs(f"{SITE}/a", "refs/heads/main")


def test_settings_that_do_not_matter(line, git):
    git.settings |= {"http.postBuffer": "1", "core.editor": "x", "http.sslBackend": "schannel"}
    assert line.refs(f"{SITE}/a", "refs/heads/main")


@pytest.mark.parametrize(
    "name", ("credential.usehttppath", "credential.https://git.example.invalid.usehttppath")
)
def test_a_sign_in_for_every_repository_is_left_to_git(line, server, git, name):
    server.private = {"/a"}
    git.settings[name] = "true"
    with pytest.raises(Unfit):
        line.refs(f"{SITE}/a", "refs/heads/main")
    assert not git.asked


@pytest.mark.parametrize(
    ("error", "words"),
    (
        (socket.gaierror(), "Could not resolve host"),
        (TimeoutError(), "timed out after"),
        (ConnectionRefusedError(), "Failed to connect"),
    ),
)
def test_no_network_is_told_in_the_words_of_git(git, monkeypatch, error, words):
    def refuse(self, address):
        class Broken:
            sock = None

            def request(self, *args):
                raise error

            def close(self):
                pass

        return Broken()

    monkeypatch.setattr(Wire, "_connection", refuse)
    with pytest.raises(GitError, match=words):
        Wire(git).refs(f"{SITE}/a", "refs/heads/main")
    assert Wire(git).is_public(f"{SITE}/a") is None


def test_a_wrong_certificate_is_left_to_git():
    found = Wire._trouble(Address("h", 443, "/"), ssl.SSLCertVerificationError("self-signed"))
    assert isinstance(found, Unfit)
    assert isinstance(Wire._trouble(Address("h", 443, "/"), http.client.BadStatusLine("x")), Unfit)


def test_cancelling_ends_a_question(git, monkeypatch, server):
    token = cancel.Token()

    class Waiting(http.client.HTTPConnection):
        def getresponse(self):
            token.cancel()
            return super().getresponse()

    monkeypatch.setattr(
        Wire, "_connection", lambda self, a: Waiting("127.0.0.1", server.port, timeout=5)
    )
    before = cancel.current.set(token)
    try:
        with pytest.raises(cancel.Cancelled):
            Wire(git).refs(f"{SITE}/a", "refs/heads/main")
    finally:
        cancel.current.reset(before)


def test_a_proxy_of_the_environment(git, monkeypatch):
    for name in ("https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    line = Wire(git)
    assert line._proxy("github.com") is None
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    assert line._proxy("github.com") == ("proxy.invalid", 3128)
    monkeypatch.setenv("NO_PROXY", "localhost, .github.com")
    assert line._proxy("github.com") is None and line._proxy("api.github.com") is None
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("HTTPS_PROXY", "socks5://proxy.invalid:1080")
    with pytest.raises(Unfit):
        line._proxy("github.com")


def test_the_address_in_the_commits_of_the_user(git, tmp_path):
    line = Wire(git)
    assert line.own_email(tmp_path) == "ada@example.invalid"
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[user]\n\temail = work@example.invalid\n")
    assert line.own_email(tmp_path) == "work@example.invalid"
