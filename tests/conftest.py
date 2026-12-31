import os
import subprocess
from pathlib import Path

import pytest

from flowcodr.engine import Engine
from flowcodr.git import Git
from flowcodr.keyboard import Keyboard
from flowcodr.keys import KEYS
from flowcodr.theme import load_fonts

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def no_countdown(monkeypatch):
    """Closing after Patch all counts down, and no test has to sit through that."""
    monkeypatch.setattr("flowcodr.batchview.CLOSE_SECONDS", 0)


@pytest.fixture(autouse=True)
def no_downloads(monkeypatch):
    """No test asks GitHub for pictures."""

    def refuse(address):
        raise OSError("No network in tests")

    monkeypatch.setattr("flowcodr.avatars.load", refuse)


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
    result = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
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
