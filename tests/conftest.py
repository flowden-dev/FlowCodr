import os
import subprocess
import sys
from pathlib import Path

import pytest

from flowcodr.engine import Engine
from flowcodr.git import Git
from flowcodr.keyboard import Keyboard
from flowcodr.keys import KEYS
from flowcodr.theme import load_fonts

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Git for Windows changes line endings unless somebody tells it not to
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
# what the machines of CI have, so a test that is left out there without anybody noticing fails
NEEDED = ("needs Visual Studio", "needs the .NET SDK", "no compiler for")


OWN_SETTINGS = """[user]
	name = Test
	email = test@example.invalid
[commit]
	gpgSign = false
[core]
	autocrlf = false
"""


def _asked_by_a_test() -> bool:
    return Path(sys._getframe(2).f_code.co_filename).parent == Path(__file__).parent


def write_text(self, data, encoding=None, errors=None, newline=None, *, usual=Path.write_text):
    """A test writes the same bytes on every system. The program itself is not changed by this."""
    if _asked_by_a_test():
        encoding, newline = encoding or "utf-8", "\n" if newline is None else newline
    return usual(self, data, encoding, errors, newline)


def read_text(self, encoding=None, *args, usual=Path.read_text, **options):
    encoding = encoding or ("utf-8" if _asked_by_a_test() else None)
    return usual(self, encoding, *args, **options)


Path.write_text, Path.read_text = write_text, read_text


def pytest_make_parametrize_id(val, argname):
    """A long value is no name. Pytest keeps the name in the environment, which has a limit."""
    if isinstance(val, str | bytes) and len(val) > 200:
        return f"{argname} of {len(val)}"
    return None


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if report.skipped and os.environ.get("FLOWCODR_TESTS") == "complete":
        reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else ""
        if any(part in reason for part in NEEDED):
            report.outcome = "failed"
            report.longrepr = f"Not left out here: {reason}"
    return report


@pytest.fixture(autouse=True)
def no_countdown(monkeypatch):
    """Closing after Patch all counts down, and no test has to sit through that."""
    monkeypatch.setattr("flowcodr.batchview.CLOSE_SECONDS", 0)


@pytest.fixture(autouse=True)
def no_downloads(monkeypatch):
    """No test asks GitHub for pictures or any other server for its branches."""

    def refuse(address):
        raise OSError("No network in tests")

    monkeypatch.setattr("flowcodr.avatars.load", refuse)
    monkeypatch.setattr("flowcodr.wire.Wire._connection", lambda self, address: refuse(address))


@pytest.fixture(autouse=True)
def no_sounds(monkeypatch):
    """Tests are silent. What would have been played is on this list."""
    played = []
    monkeypatch.setattr("flowcodr.sounds._out", played.append)
    return played


@pytest.fixture(autouse=True)
def american_keyboard(monkeypatch):
    """The hotkeys depend on the keyboard, so it is the same one on every system."""
    monkeypatch.setattr("flowcodr.keyboard.detect", Keyboard)
    KEYS.use({}, Keyboard())


@pytest.fixture(scope="session")
def qapp(qapp):
    """The bundled fonts, so sizes are the same on every system."""
    ui, _ = load_fonts()
    font = qapp.font()
    font.setFamily(ui)
    qapp.setFont(font)
    return qapp


def run(repo: Path, *args: str) -> bytes:
    """Runs Git. A new repository gets an author of its own and nothing from the settings of the
    user, because a machine of CI has none and that of a developer may sign every commit."""
    result = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    if args[0] in ("init", "clone") and "--bare" not in args:
        # the folder is named at the end, or it is the one of the command
        place = repo if args[0] == "init" else repo / args[-1]
        with (place / ".git" / "config").open("a", encoding="utf-8") as settings:
            settings.write(OWN_SETTINGS)
    return result.stdout


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repository with spaces ü &"
    path.mkdir()
    run(path, "init", "-q")
    run(path, "config", "commit.gpgSign", "false")
    hooks = tmp_path / "empty-hooks"
    hooks.mkdir()
    run(path, "config", "core.hooksPath", str(hooks))
    run(path, "config", "user.name", "Test")
    run(path, "config", "user.email", "test@example.invalid")
    run(path, "config", "core.autocrlf", "false")
    (path / "hello.cpp").write_bytes(b"int main() {\n    return 1;\n}\n")
    run(path, "add", ".")
    run(path, "commit", "-qm", "base")
    return path


@pytest.fixture
def engine(tmp_path):
    return Engine(Git(), tmp_path / "application-data")


@pytest.fixture
def patch(repo):
    from flowcodr.patch import Patch

    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 2;\n}\n")
    raw = run(repo, "diff", "--binary")
    run(repo, "checkout", "--", "hello.cpp")
    return Patch.parse(raw, "hello.patch")


@pytest.fixture
def cpp_repo(repo):
    """The repository with a Visual Studio solution, committed."""
    from cpp_project import fill

    fill(repo)
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "solution")
    return repo


@pytest.fixture
def studio(monkeypatch, tmp_path):
    from cpp_project import install_studio

    return install_studio(monkeypatch, tmp_path / "studio")


@pytest.fixture
def menus(monkeypatch):
    """Menus are not opened but collected. Name the module that opens them."""
    from PySide6.QtWidgets import QMenu

    opened = []

    class Menu(QMenu):
        def exec(self, *_):
            opened.append(self)

    def watch(*modules):
        for module in modules:
            monkeypatch.setattr(f"flowcodr.{module}.QMenu", Menu)
        return opened

    return watch
