"""The side panel with the list of the repositories: which part of them is shown, a search, and
how they are sorted. The views of the repositories and of the builds both have one."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QMenu, QVBoxLayout, QWidget

from . import icons
from .buildsetup import small_button
from .components import SearchField, rule
from .repolist import RepoList
from .scopes import Scopes
from .sidepanel import MIN_WIDTH, PanelHeader

# with more repositories than this the search is always there
MANY = 24


class RepoPanel(QWidget):
    # other words are searched for
    searched = Signal()
    # other sections, another order, or a section was opened or closed
    rearranged = Signal()

    def __init__(self, view, panels, name: str, groups, sorts, add_tip: str, add):
        """`groups` and `sorts` are the choices of the list as pairs of a key and a text. The
        first one of each is the default. `name` is where they are kept."""
        super().__init__()
        self.view, self.host, self.name = view, view.host, name
        self.groups, self.sorts = dict(groups), dict(sorts)
        self.setObjectName("sidebar")
        self.setMinimumWidth(MIN_WIDTH)
        saved = self.host.store.get(f"{name}_list", {})
        saved = saved if isinstance(saved, dict) else {}
        group, sort, closed = (saved.get(part) for part in ("group", "sort", "closed"))
        self.group = group if group in self.groups else next(iter(self.groups))
        self.sort = sort if sort in self.sorts else next(iter(self.sorts))
        self.closed = (
            {key for key in closed if isinstance(key, str)} if (isinstance(closed, list)) else set()
        )
        self._many = False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.header = PanelHeader(panels, view, "Repositories")
        self.scopes = Scopes(self.host, self)
        self.search_button = small_button("search", "Search repositories", self.find)
        # everything about the list is in one menu, the place of the panel too
        self.panels, more = panels, self.header.menu_button
        more.setIcon(icons.icon("sliders"))
        more.setToolTip("List")
        more.setAccessibleName("List")
        menu = QMenu(more)
        menu.aboutToShow.connect(lambda: self.fill_menu(menu))
        more.setMenu(menu)
        for button in (*self.scopes.buttons, self.search_button):
            # the first buttons of the view would take the focus when it opens
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            self.header.add_button(button)
        column.addWidget(self.header)
        column.addWidget(rule())
        self.search = SearchField("search", "Search repositories")
        self.search.setAccessibleName("Search repositories")
        self.search.installEventFilter(self)
        self._holder = QWidget()
        holder = QVBoxLayout(self._holder)
        holder.setContentsMargins(8, 4, 8, 4)
        holder.addWidget(self.search)
        column.addWidget(self._holder)
        self._holder.hide()
        self.list = RepoList(view)
        self.list.set_compact(self.host.store.get("compact_lists", False) is True)
        self.list.typed.connect(self.find)
        self.list.section_clicked.connect(self.toggle_section)
        self.list.set_add(add_tip, add)
        self.add_button = self.list.add_row
        column.addWidget(self.list, 1)
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(80)
        self._typed.timeout.connect(self.searched)
        self.search.textChanged.connect(self._typed.start)

    # search

    @property
    def words(self) -> list[str]:
        return self.search.text().casefold().split()

    def find(self, begin: str = ""):
        """Open the search, with the first letter if one was typed in the list."""
        self._holder.show()
        self.search_button.hide()
        self.search.setFocus()
        if begin:
            self.search.setText(self.search.text() + begin)
        else:
            self.search.selectAll()

    def end_search(self) -> bool:
        """Back to the whole list. Tells whether it was shorter."""
        shorter = bool(self.search.text())
        if shorter:
            self.search.clear()
            self.search_now()
        self._show_search()
        return shorter

    def search_now(self):
        """What was typed counts at once, so Enter never acts on the list from before."""
        if self._typed.isActive():
            self._typed.stop()
            self.searched.emit()

    def show_number(self, listed: int, whole: int):
        """How much of the list is shown. A long one always has its search."""
        self.header.say(f"{whole:,}" if listed == whole else f"{listed:,} of {whole:,}")
        self._many = whole > MANY
        self._show_search()

    def _show_search(self):
        shown = self._many or bool(self.search.text()) or self.search.hasFocus()
        if self._holder.isVisibleTo(self) != shown:
            self._holder.setVisible(shown)
        self.search_button.setVisible(not shown)

    def eventFilter(self, watched, event):
        if watched is self.search and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.search_now()
                self.list.setFocus()
                return True
            if event.key() == Qt.Key.Key_Escape:
                self.list.setFocus()
                self.end_search()
                return True
        elif watched is self.search and event.type() == QEvent.Type.FocusOut:
            QTimer.singleShot(0, self, self._show_search)
        return super().eventFilter(watched, event)

    def nothing(self, counted: bool) -> str:
        """Why the list has no row. `counted` is for the numbers of the bar."""
        if counted or self.words:
            return "No match"
        return "No favorites" if self.host.projects.scope.favorites else "No repositories"

    # sections and order

    def shut(self, counted: bool) -> set[str]:
        """The closed sections. A search and the numbers of the bar look into all of them."""
        return set() if self.words or counted else self.closed

    def _keep(self):
        saved = {"group": self.group, "sort": self.sort, "closed": sorted(self.closed)}
        self.host.save_later(lambda: self.host.store.set(f"{self.name}_list", saved))

    def toggle_section(self, key: str):
        self.closed ^= {key}
        self._keep()
        self.rearranged.emit()

    def open_section(self, key: str):
        if key in self.closed:
            self.toggle_section(key)

    def close_all(self, keys):
        self.closed = set(keys)
        self._keep()
        self.rearranged.emit()

    def choose_group(self, group: str):
        self.group = group
        self._keep()
        self.rearranged.emit()

    def choose_sort(self, sort: str):
        self.sort = sort
        self._keep()
        self.rearranged.emit()

    def fill_menu(self, menu: QMenu):
        menu.clear()
        for title, icon, choices, chosen, choose in (
            ("Group by", "layers", self.groups, self.group, self.choose_group),
            ("Sort by", "sort", self.sorts, self.sort, self.choose_sort),
        ):
            part = menu.addMenu(icons.icon(icon), title)
            group = QActionGroup(part)
            for key, text in choices.items():
                action = part.addAction(text)
                action.setCheckable(True)
                action.setChecked(key == chosen)
                action.triggered.connect(lambda _=False, key=key, choose=choose: choose(key))
                group.addAction(action)
        menu.addSeparator()
        compact = menu.addAction("Compact")
        compact.setCheckable(True)
        compact.setChecked(self.list.itemDelegate().compact)
        compact.triggered.connect(self.host.set_compact_lists)
        keys = self.view.sections()
        if keys:
            shut = set(keys) <= self.closed
            menu.addAction(
                icons.icon("chevrons-down" if shut else "chevrons-up"),
                "Open all" if shut else "Close all",
                lambda: self.close_all(() if shut else keys),
            )
        self.view.fill_list_menu(menu)
        menu.addSeparator()
        place = menu.addMenu(icons.icon("panel-left"), "Position")
        self.panels.fill_menu(place)
