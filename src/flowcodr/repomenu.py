"""The places a repository leads to: its folder, a terminal, Visual Studio and the browser. The
bars and the menus of the views share them."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMenu

from . import icons
from .desktop import open_terminal, open_with_system
from .keys import in_menu


def solution_of(host, root: str) -> Path | None:
    """The Visual Studio solution of a repository, if it is built from one."""
    plan = host.builds.plan(root)
    opens = bool(plan.solution) and plan.kind in ("native", "sharp")
    return Path(root) / plan.solution if opens else None


def show_folder(root: str):
    QDesktopServices.openUrl(QUrl.fromLocalFile(root))


def show_terminal(host, root: str):
    host.launch(lambda: open_terminal(Path(root)))


def show_solution(host, root: str):
    solution = solution_of(host, root)
    if solution is not None:
        host.launch(lambda: open_with_system(solution))


def page_of(host, root: str) -> str:
    found = host.repos.look_of(root)
    return found.page if found is not None else ""


def show_page(host, root: str):
    if page := page_of(host, root):
        QDesktopServices.openUrl(QUrl(page))


def service_of(page: str) -> str:
    """The name of a well-known server, nothing for any other one."""
    host = QUrl(page).host().casefold().removeprefix("www.")
    known = {"github.com": "GitHub", "gitlab.com": "GitLab", "bitbucket.org": "Bitbucket"}
    return known.get(host, "")


def show_history(host, root: str):
    """The patches that were applied to a repository."""
    host.show_history_of(root)


def add_places(menu: QMenu, host, root: str, history: bool = True):
    there = Path(root).is_dir()
    add = menu.addAction
    entries = [
        add(icons.icon("folder"), in_menu("Open folder", "reveal"), lambda: show_folder(root)),
        add(icons.icon("terminal"), "Open terminal", lambda: show_terminal(host, root)),
    ]
    if solution_of(host, root) is not None:
        entries.append(
            add(icons.icon("studio"), "Open in Visual Studio", lambda: show_solution(host, root))
        )
    for entry in entries:
        entry.setEnabled(there)
    if history:
        add(icons.icon("history"), "Applied patches", lambda: show_history(host, root))
    if page_of(host, root):
        where = f"Open on {service}" if (service := service_of(page_of(host, root))) else ""
        add(icons.icon("external"), where or "Open in browser", lambda: show_page(host, root))
    add(icons.icon("copy"), "Copy path", lambda: QApplication.clipboard().setText(root))
