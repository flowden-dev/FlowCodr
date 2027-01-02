"""The side panel of a view: docked left or right, floating, or hidden. The patches share one
layout and the builds have their own. Both are kept in the settings."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QActionGroup, QColor, QGuiApplication, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .components import DRAG_PACE, Pace
from .desktop import wants_motion
from .keys import in_menu
from .popups import tool_button
from .theme import C

WIDTH = 300
MIN_WIDTH = 220
MIN_HEIGHT = 320
FLOATING_SIZE = QSize(WIDTH, 620)
# how close to an edge the mouse has to be to dock there
CATCH = 72
EDGE = 4
# milliseconds for the way in or out
SLIDE = 170
SIDES = ("left", "right")


@dataclass
class Layout:
    side: str = "left"
    floating: bool = False
    # only until the program ends, so it never starts without its panel
    hidden: bool = False
    width: int = WIDTH
    # x, y, width and height of the floating window
    place: tuple[int, ...] = ()

    @classmethod
    def load(cls, saved) -> Layout:
        layout = cls()
        if not isinstance(saved, dict):
            return layout
        if saved.get("side") in SIDES:
            layout.side = saved["side"]
        layout.floating = saved.get("floating") is True
        width, place = saved.get("width"), saved.get("place")
        if type(width) is int and MIN_WIDTH <= width <= 2000:
            layout.width = width
        if isinstance(place, list) and len(place) == 4:
            if all(type(n) is int and abs(n) < 100_000 for n in place):
                layout.place = tuple(place)
        return layout


class PanelHeader(QWidget):
    """The line at the top of the panel that it is dragged by."""

    # with the line below it as high as the row of pages beside it
    HEIGHT = 33

    def __init__(self, panels: SidePanels, tab, title: str = "Files"):
        super().__init__()
        self.panels, self.tab = panels, tab
        self.setObjectName("panelHeader")
        self.setFixedHeight(self.HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setAccessibleName("Side panel")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 6, 0)
        row.setSpacing(8)
        self.title = QLabel(title)
        self.title.setObjectName("section")
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.title)
        # how much of the list is shown
        self.note = QLabel()
        self.note.setObjectName("faint")
        self.note.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.note.hide()
        row.addWidget(self.note)
        row.addStretch(1)
        self._row = QHBoxLayout()
        self._row.setSpacing(2)
        row.addLayout(self._row)
        self.menu_button = tool_button("chevron-down", "Panel position")
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu_button.setFixedSize(24, 26)
        menu = QMenu(self.menu_button)
        menu.aboutToShow.connect(lambda: panels.fill_menu(menu))
        self.menu_button.setMenu(menu)
        self._row.addWidget(self.menu_button)
        self._pressed: QPoint | None = None
        self._dragging = False
        self._pace = Pace(DRAG_PACE, panels.drag_to, self)

    def add_button(self, button: QToolButton):
        """A button of the list below, before the one for the position."""
        button.setFixedSize(24, 26)
        self._row.insertWidget(self._row.count() - 1, button)

    def say(self, text: str):
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(C.OUTLINE if self.underMouse() else C.LINE_STRONG))
        last = self.title if self.note.isHidden() else self.note
        left = last.geometry().right() + 10
        middle = self.height() // 2
        buttons = self.findChildren(QToolButton, options=Qt.FindChildOption.FindDirectChildrenOnly)
        right = min(b.x() for b in buttons if b.isVisibleTo(self))
        for column, x in enumerate(range(left, right - 8, 4)):
            for y in (middle - 3, middle + 1) if column % 2 == 0 else (middle - 1,):
                painter.drawRect(x, y, 1, 1)

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = event.globalPosition().toPoint()

    def mouseMoveEvent(self, event):
        if self._pressed is None:
            return
        point = event.globalPosition().toPoint()
        if not self._dragging:
            far = (point - self._pressed).manhattanLength() >= QApplication.startDragDistance()
            if not far:
                return
            self._dragging = True
            self.panels.begin_drag(self.tab, self._pressed)
        self._pace.step(point)

    def mouseReleaseEvent(self, event):
        self._pace.drop()
        dragging, self._dragging, self._pressed = self._dragging, False, None
        if dragging:
            self.panels.drop(event.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = None
            self.panels.toggle_floating()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._dragging:
            self._pace.drop()
            self._dragging, self._pressed = False, None
            self.panels.cancel_drag()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        self.panels.fill_menu(menu)
        menu.exec(event.globalPos())
        menu.deleteLater()


class DragGhost(QWidget):
    """A picture of the docked panel at the mouse. The panel itself moves when it is dropped."""

    def __init__(self, parent, picture: QPixmap):
        super().__init__(
            parent,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setWindowOpacity(0.8)
        self.picture = picture
        self.resize(picture.deviceIndependentSize().toSize())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self.picture)
        painter.setPen(QColor(C.SIGNAL))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


class DockGuides(QWidget):
    """Shows where the panel can go while it is dragged, and the place it would take.

    It stands on a picture of what is below, so the editors there are not painted again with
    every step."""

    SIZE = 40

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.below = QPixmap()
        self.target = ""
        self.width_wanted = WIDTH
        self.hide()

    def side_at(self, point: QPoint) -> str:
        if not self.rect().adjusted(-CATCH, 0, CATCH, 0).contains(point):
            return ""
        if point.x() < CATCH:
            return "left"
        return "right" if point.x() >= self.width() - CATCH else ""

    def aim(self, side: str):
        if side == self.target:
            return
        changed = [name for name in (side, self.target) if name]
        self.target = side
        for name in changed:
            self.update(self.preview(name).united(self.guide(name)))

    def begin(self, below: QPixmap):
        self.below, self.target = below, ""
        self.show()
        self.raise_()

    def end(self):
        self.hide()
        self.below = QPixmap()

    def preview(self, side: str) -> QRect:
        width = min(self.width_wanted, self.width() // 2)
        return QRect(0 if side == "left" else self.width() - width, 0, width, self.height())

    def guide(self, side: str) -> QRect:
        x = 14 if side == "left" else self.width() - 14 - self.SIZE
        return QRect(x, (self.height() - self.SIZE) // 2, self.SIZE, self.SIZE)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setClipRect(event.rect())
        painter.drawPixmap(0, 0, self.below)
        if self.target:
            area = self.preview(self.target)
            fill = QColor(C.SIGNAL)
            fill.setAlpha(60)
            painter.fillRect(area, fill)
            painter.setPen(QColor(C.SIGNAL))
            painter.drawRect(area.adjusted(0, 0, -1, -1))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for side in SIDES:
            box, chosen = self.guide(side), side == self.target
            painter.setPen(QPen(QColor(C.SIGNAL if chosen else C.LINE_STRONG), 1))
            painter.setBrush(QColor(C.SIGNAL_SOFT if chosen else C.RAISED))
            painter.drawRoundedRect(QRectF(box).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            icons.icon(f"panel-{side}", "signal" if chosen else "dim").paint(
                painter, box.adjusted(9, 9, -9, -9)
            )


class Slide(QWidget):
    """Moves pictures of the panel and of what is beside it while the panel comes or goes. Both
    have their final place already below, so nothing is laid out or painted again on the way."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.panel, self.beside = QPixmap(), QPixmap()
        self.side, self.shown = "left", 1.0
        self._way = QVariantAnimation(self)
        self._way.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._way.valueChanged.connect(self._step)
        self._way.finished.connect(self.end)
        self.hide()

    @property
    def running(self) -> bool:
        return not self.isHidden()

    def begin(self, panel: QPixmap, beside: QPixmap, side: str, opens: bool):
        """From where it is at the moment, also when it has to turn around on the way."""
        start = self.shown if self.running else float(not opens)
        self._way.stop()
        self.panel, self.beside, self.side = panel, beside, side
        self._way.setDuration(SLIDE)
        self._way.setStartValue(start)
        self._way.setEndValue(float(opens))
        self._step(start)
        self.show()
        self.raise_()
        self._way.start()

    def _step(self, value):
        self.shown = float(value)
        self.update()

    def end(self):
        self._way.stop()
        self.hide()
        self.panel, self.beside = QPixmap(), QPixmap()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(C.CODE))
        wide = self.panel.deviceIndependentSize().width()
        seen = round(wide * self.shown)
        if self.side == "left":
            painter.drawPixmap(seen, 0, self.beside)
            painter.drawPixmap(round(seen - wide), 0, self.panel)
        else:
            painter.drawPixmap(0, 0, self.beside)
            painter.drawPixmap(self.width() - seen, 0, self.panel)
            painter.fillRect(self.width() - seen, 0, 1, self.height(), QColor(C.LINE))


class FloatingPanel(QWidget):
    """The window of the panel while it is not docked. It holds the panels of all tabs."""

    placed = Signal()

    def __init__(self, parent, panels: SidePanels):
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.panels = panels
        self.setObjectName("floatingPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setWindowTitle("Side panel")
        self.setMouseTracking(True)
        self.setMinimumSize(MIN_WIDTH + 2 * EDGE, MIN_HEIGHT)
        column = QVBoxLayout(self)
        column.setContentsMargins(EDGE, EDGE, EDGE, EDGE)
        self.stack = QStackedWidget()
        column.addWidget(self.stack)

    def _edges(self, point: QPoint) -> Qt.Edge:
        edges = Qt.Edge(0)
        reach = EDGE + 4
        if point.x() < reach:
            edges |= Qt.Edge.LeftEdge
        elif point.x() >= self.width() - reach:
            edges |= Qt.Edge.RightEdge
        if point.y() < reach:
            edges |= Qt.Edge.TopEdge
        elif point.y() >= self.height() - reach:
            edges |= Qt.Edge.BottomEdge
        return edges

    def mouseMoveEvent(self, event):
        edges = self._edges(event.position().toPoint())
        across = edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge)
        down = edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge)
        if across and down:
            falling = edges in (
                Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
                Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
            )
            shape = Qt.CursorShape.SizeFDiagCursor if falling else Qt.CursorShape.SizeBDiagCursor
        elif across:
            shape = Qt.CursorShape.SizeHorCursor
        elif down:
            shape = Qt.CursorShape.SizeVerCursor
        else:
            shape = Qt.CursorShape.ArrowCursor
        self.setCursor(shape)

    def mousePressEvent(self, event):
        edges = self._edges(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and edges and self.windowHandle():
            self.windowHandle().startSystemResize(edges)

    def moveEvent(self, event):
        super().moveEvent(event)
        self.placed.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.placed.emit()

    def closeEvent(self, event):
        # Alt+F4 hides it like the button does. The program closes it too when it ends
        event.ignore()
        if event.spontaneous():
            self.panels.set_hidden(True)


class SidePanels(QObject):
    """Puts the side panels of a view where the user wants them. A tab has its panel in
    `sidebar`, both in a `splitter` with what is `beside` it, and knows how to give the focus
    to one of them."""

    changed = Signal()

    def __init__(self, window, setting: str = "side_panel"):
        super().__init__(window)
        self.window, self.setting = window, setting
        self.layout = Layout.load(window.store.get(setting))
        self.front = None
        self.tabs: list = []
        # tabs behind the one in front get the layout when they are shown
        self._late: set = set()
        self._frame: FloatingPanel | None = None
        self._ghost: DragGhost | None = None
        self._grip = QPoint()
        self._start = QPoint()
        self._drag = None
        self.guides = DockGuides(window)
        self.slide = Slide(window)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self.save)
        window.installEventFilter(self)

    # tabs

    def add(self, tab):
        self.tabs.append(tab)
        self._late.add(tab)
        tab.splitter.splitterMoved.connect(lambda *_: self._splitter_moved(tab))

    def remove(self, tab):
        if tab in self.tabs:
            self.tabs.remove(tab)
        self._late.discard(tab)
        if self._drag is tab:
            self.cancel_drag()
        if self._frame is not None and self._frame.stack.indexOf(tab.sidebar) >= 0:
            self._frame.stack.removeWidget(tab.sidebar)
            tab.sidebar.setParent(tab)
        if self.front is tab:
            self.front = None
            self._show_frame()

    def show(self, tab):
        """The tab in front changed. None stands for a page without a patch."""
        self.slide.end()
        self.front = tab
        if tab in self._late:
            self._arrange(tab)
        elif tab is not None:
            self.fit(tab)
        self._show_frame()
        self.changed.emit()

    def fit(self, tab):
        """Give the docked panel its width and the comparison the rest."""
        splitter, total = tab.splitter, tab.splitter.width()
        at = splitter.indexOf(tab.sidebar)
        if at < 0 or self.layout.hidden:
            return
        width = min(self.layout.width, max(MIN_WIDTH, total // 2))
        if splitter.sizes()[at] != width:
            sizes = [width, max(1, total - width)]
            splitter.setSizes(sizes if at == 0 else sizes[::-1])

    def _splitter_moved(self, tab):
        at = tab.splitter.indexOf(tab.sidebar)
        if at >= 0 and not self.layout.hidden:
            self.layout.width = max(MIN_WIDTH, tab.splitter.sizes()[at])
            self._save_timer.start()

    # places

    def _arrange(self, tab):
        self._late.discard(tab)
        panel, splitter, layout = tab.sidebar, tab.splitter, self.layout
        if layout.floating:
            stack = self.frame().stack
            if stack.indexOf(panel) < 0:
                stack.addWidget(panel)
            if tab is self.front:
                stack.setCurrentWidget(panel)
            return
        if self._frame is not None:
            self._frame.stack.removeWidget(panel)
        at = SIDES.index(layout.side)
        if splitter.indexOf(panel) != at:
            splitter.insertWidget(at, panel)
        splitter.setStretchFactor(splitter.indexOf(panel), 0)
        splitter.setStretchFactor(splitter.indexOf(tab.beside), 1)
        for i in range(splitter.count()):
            splitter.setCollapsible(i, False)
        panel.setVisible(not layout.hidden)
        self.fit(tab)

    def apply(self, save: bool = True):
        front = self.front
        focused = QApplication.focusWidget()
        inside = front is not None and focused is not None and front.sidebar.isAncestorOf(focused)
        self._late = set(self.tabs)
        if front is not None:
            self._arrange(front)
        self._show_frame()
        if inside and self.layout.hidden:
            front.focus_beside()
        if save:
            self.save()
        self.changed.emit()

    def save(self):
        self._save_timer.stop()
        saved = asdict(self.layout) | {"place": list(self.layout.place)}
        del saved["hidden"]
        self.window.save_later(lambda: self.window.store.set(self.setting, saved))

    def dock(self, side: str):
        self.layout.side, self.layout.floating, self.layout.hidden = side, False, False
        self.apply()

    def float_at(self, place: QRect | None = None):
        self.layout.floating, self.layout.hidden = True, False
        if place is not None:
            self.layout.place = place.getRect()
        self._place_frame()
        self.apply()

    def toggle_floating(self):
        self.dock(self.layout.side) if self.layout.floating else self.float_at()

    def set_hidden(self, hidden: bool):
        if hidden == self.layout.hidden:
            return
        tab, layout = self.front, self.layout
        moves = tab is not None and not layout.floating and tab.splitter.isVisible()
        if not moves or not wants_motion():
            layout.hidden = hidden
            self.apply()
            return
        # the wide picture of the two, so nothing is missing at the edge on the way
        first = (tab.sidebar if hidden else tab.beside).grab()
        layout.hidden = hidden
        self.apply()
        tab.splitter.refresh()
        second = (tab.beside if hidden else tab.sidebar).grab()
        root = self.window.centralWidget()
        self.slide.setParent(root)
        corner = tab.splitter.mapTo(root, QPoint(0, 0))
        self.slide.setGeometry(QRect(corner, tab.splitter.size()))
        panel, beside = (first, second) if hidden else (second, first)
        self.slide.begin(panel, beside, layout.side, not hidden)

    def toggle(self):
        if self.front is not None:
            self.set_hidden(not self.layout.hidden)

    def reset(self):
        self.layout = Layout()
        self.apply()

    def fill_menu(self, menu: QMenu):
        menu.clear()
        group = QActionGroup(menu)
        layout = self.layout
        for text, icon, chosen, slot in (
            ("Left", "panel-left", (False, "left"), lambda: self.dock("left")),
            ("Right", "panel-right", (False, "right"), lambda: self.dock("right")),
            ("Floating", "panel-float", (True, ""), self.float_at),
        ):
            action = menu.addAction(icons.icon(icon), text)
            action.setCheckable(True)
            action.setChecked(chosen == (layout.floating, "" if layout.floating else layout.side))
            action.triggered.connect(lambda _=False, slot=slot: slot())
            group.addAction(action)
        menu.addSeparator()
        hide = menu.addAction(icons.icon("eye-off"), in_menu("Hide", "panel"))
        hide.triggered.connect(lambda: self.set_hidden(True))

    # the floating window

    def frame(self) -> FloatingPanel:
        if self._frame is None:
            self._frame = FloatingPanel(self.window, self)
            self._place_frame()
            self._frame.placed.connect(self._frame_placed)
        return self._frame

    def _place_frame(self):
        """Where it was, or beside the rail when that screen is gone."""
        frame = self.frame()
        place = QRect(*self.layout.place) if self.layout.place else QRect()
        grip = place.topLeft() + QPoint(place.width() // 2, PanelHeader.HEIGHT // 2)
        if place.isEmpty() or QGuiApplication.screenAt(grip) is None:
            corner = self.window.stack.mapToGlobal(QPoint(32, 48))
            place = QRect(corner, FLOATING_SIZE)
        frame.setGeometry(place)

    def _frame_placed(self):
        frame = self._frame
        if frame.isVisible() and self.layout.floating:
            self.layout.place = frame.geometry().getRect()
            self._save_timer.start()

    def _show_frame(self):
        if self._frame is None:
            return
        layout, front = self.layout, self.front
        wanted = layout.floating and not layout.hidden and front is not None
        if wanted:
            self._frame.stack.setCurrentWidget(front.sidebar)
            focused = self._frame.focusWidget()
            if focused is None or not front.sidebar.isAncestorOf(focused):
                front.focus_panel()
        self._frame.setVisible(wanted and self.window.isVisible())

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.slide.end()
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            QTimer.singleShot(0, self, self._show_frame)
        return super().eventFilter(watched, event)

    # dragging

    def begin_drag(self, tab, pressed: QPoint):
        self._drag = tab
        panel = tab.sidebar
        if self.layout.floating:
            self._start = self.frame().pos()
        else:
            self._start = panel.mapToGlobal(QPoint(0, 0))
            self._ghost = DragGhost(self.window, panel.grab())
            self._ghost.move(self._start)
            self._ghost.show()
        self._grip = pressed - self._start
        root = self.window.centralWidget()
        self.guides.setParent(root)
        corner = tab.splitter.mapTo(root, QPoint(0, 0))
        self.guides.setGeometry(QRect(corner, tab.splitter.size()))
        self.guides.width_wanted = self.layout.width
        self.guides.begin(tab.splitter.grab())

    def drag_to(self, point: QPoint):
        if self._drag is None:
            return
        (self._ghost or self.frame()).move(point - self._grip)
        self.guides.aim(self.guides.side_at(self.guides.mapFromGlobal(point)))

    def drop(self, point: QPoint):
        if self._drag is None:
            return
        side = self.guides.side_at(self.guides.mapFromGlobal(point))
        size = self._drag.sidebar.size()
        docked = not self.layout.floating
        self._end_drag()
        if side:
            if not docked:
                # the next time it floats, it is back where it was before this drag
                self.layout.place = (*self._start.toTuple(), *self.layout.place[2:])
            self.dock(side)
        elif docked:
            height = max(MIN_HEIGHT, min(size.height(), FLOATING_SIZE.height()))
            place = QRect(point - self._grip, QSize(size.width() + 2 * EDGE, height))
            self.float_at(place)
        else:
            self.save()

    def cancel_drag(self):
        if self._drag is not None:
            if self._ghost is None:
                self.frame().move(self._start)
            self._end_drag()

    def _end_drag(self):
        self._drag = None
        self.guides.end()
        if self._ghost is not None:
            self._ghost.hide()
            self._ghost.deleteLater()
            self._ghost = None
