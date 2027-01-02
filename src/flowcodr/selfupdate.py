"""FlowCodr applied a patch to its own repository. The installed program is older then, so it
closes, the setup of the repository installs the new one, and it opens again."""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from . import __version__
from .components import IconLabel
from .storage import data_directory

SETUP = "Setup-Windows.cmd"
PACKAGE = "src/flowcodr"
# seconds to say no
COUNTDOWN = 5
# an update that did not come back in this time is forgotten
LOST = 30 * 60
# of this process. The setup looks for a Python of its own
_OWN = {"PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE", "VIRTUAL_ENV", "__PYVENV_LAUNCHER__"}
WAIT_FOR = "FLOWCODR_WAIT_FOR"
log = logging.getLogger("flowcodr")


def is_source(root: Path) -> bool:
    """Whether a folder is the repository of this program."""
    try:
        project = (root / "pyproject.toml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    named = re.search(r'(?m)^name\s*=\s*"flowcodr"\s*$', project, re.IGNORECASE)
    return bool(named) and (root / SETUP).is_file() and (root / PACKAGE / "__init__.py").is_file()


def version_in(root: Path) -> str:
    try:
        text = (root / PACKAGE / "__init__.py").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    found = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return found[1] if found else ""


def is_installed() -> bool:
    """Whether this process is the program that the setup installed, and not one that runs from
    a source folder or from a build."""
    runtime = data_directory() / "runtime"
    try:
        return sys.platform == "win32" and Path(sys.prefix).resolve() == runtime.resolve()
    except OSError:
        return False


def differs(root: Path, installed: Path | None = None) -> bool:
    """Whether the repository has another program than the one that runs."""
    here, there = installed or Path(__file__).parent, root / PACKAGE
    return _content(here) != _content(there)


def _content(folder: Path) -> dict[str, bytes]:
    found = {}
    for path in folder.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            try:
                # a checkout may have other line endings than an installation
                data = path.read_bytes().replace(b"\r\n", b"\n")
            except OSError:
                data = b""
            found[path.relative_to(folder).as_posix()] = data
    return found


def start_setup(root: Path) -> None:
    """Run the setup in a console of its own. It waits for the end of this process."""
    env = {name: value for name, value in os.environ.items() if name.upper() not in _OWN}
    env[WAIT_FOR] = str(os.getpid())
    subprocess.Popen(
        ["cmd.exe", "/d", "/c", f".\\{SETUP}"],
        cwd=str(root),
        env=env,
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        close_fds=True,
    )


class UpdateDialog(QDialog):
    """The last moment to say no."""

    def __init__(self, parent, version: str):
        super().__init__(parent)
        self.setWindowTitle("Update FlowCodr")
        self.left = COUNTDOWN
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 16)
        column.setSpacing(16)
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(IconLabel("refresh", "signal", 24))
        other = version and version != __version__
        self.text = QLabel(f"{__version__}  →  {version}" if other else "Same version, new code")
        self.text.setObjectName("foundText")
        head.addWidget(self.text, 1)
        column.addLayout(head)
        row = QHBoxLayout()
        row.addStretch()
        self.now = QPushButton()
        self.now.setObjectName("primary")
        self.now.clicked.connect(self.accept)
        self.later = QPushButton("Not now")
        self.later.setAutoDefault(False)
        self.later.clicked.connect(self.reject)
        row.addWidget(self.now)
        row.addWidget(self.later)
        column.addLayout(row)
        self.setMinimumWidth(320)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._say()
        self._timer.start()

    def _say(self):
        self.now.setText(f"Restart ({self.left})")

    def _tick(self):
        self.left -= 1
        if self.left <= 0:
            self._timer.stop()
            self.accept()
            return
        self._say()

    def done(self, result: int):
        self._timer.stop()
        super().done(result)


class SelfUpdate(QObject):
    """Waits until the patch is through and nothing else is open."""

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.root = ""
        self.since = 0.0
        self.dialog: UpdateDialog | None = None
        self._look = QTimer(self)
        self._look.setInterval(400)
        self._look.timeout.connect(self.look)

    @property
    def on(self) -> bool:
        return self.host.store.get("self_update", True) is not False

    @property
    def pending(self) -> bool:
        return bool(self.root)

    def applied(self, root):
        """A patch was written. Most repositories are not the one of this program."""
        if self.on and is_installed() and is_source(Path(root)):
            self.root, self.since = str(root), time.time()
            self._look.start()

    def forget(self):
        self.root = ""
        self._look.stop()

    def ready(self) -> bool:
        """Everything about the patch is done, and no other one waits for the user."""
        return self.host.idle() and all(tab.through() for tab in self.host.tabs())

    def look(self):
        if not self.pending or self.dialog is not None or not self.ready():
            return
        if self._is_broken() or not differs(Path(self.root)):
            self.forget()
            return
        dialog = self.dialog = UpdateDialog(self.host, version_in(Path(self.root)))
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.finished.connect(self._answered)
        dialog.open()

    def _is_broken(self) -> bool:
        """A build after the patch failed, so the new program would be a bad one."""
        report = self.host.builds.report(self.root)
        return report is not None and report.started >= self.since and not report.ok

    def _answered(self, result: int):
        dialog, self.dialog = self.dialog, None
        dialog.deleteLater()
        if result != QDialog.DialogCode.Accepted:
            self.forget()
            return
        # the setup starts when the window is really closed
        self.host.leave()

    def window_closed(self):
        """Also when the user closes the window before the countdown."""
        if not self.pending:
            return
        root = Path(self.root)
        self.forget()
        if not differs(root):
            return
        try:
            self.host.store.set("updating", {"from": __version__, "at": time.time()})
            start_setup(root)
        except OSError as exc:
            log.error("Setup: %s", exc)

    def came_back(self) -> str:
        """After the restart: what to tell the user, once."""
        found = self.host.store.get("updating")
        if not isinstance(found, dict):
            return ""
        self.host.store.set("updating", None)
        before, when = found.get("from"), found.get("at")
        if not isinstance(when, int | float) or time.time() - when > LOST:
            return ""
        return f"Updated to {__version__}" if before != __version__ else "FlowCodr updated"
