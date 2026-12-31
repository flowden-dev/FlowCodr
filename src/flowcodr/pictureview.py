"""Pictures before and after a patch: one below a slider, or beside each other."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QPointF, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .pictures import MAX_SIDE, Picture, Pictures, Unreadable
from .theme import C

MARGIN = 24
GRAB = 7
CHECK = 8
STEP = 1.25
ZOOM_LIMITS = (0.02, 64.0)
# small pictures are enlarged with hard pixels, but not until one pixel is a tile
ENLARGE = 8
SVG_SIDE = 2048


def draw_svg(content: bytes) -> tuple[int, int, int, int, bytes]:
    """An SVG as pixels, large enough to look sharp. Safe outside the window's thread."""
    renderer = QSvgRenderer(QByteArray(content))
    size = renderer.defaultSize()
    if not renderer.isValid() or size.isEmpty():
        raise Unreadable("Picture could not be read")
    scale = SVG_SIDE / max(size.width(), size.height())
    columns, rows = (max(1, min(MAX_SIDE, round(v * scale))) for v in (size.width(), size.height()))
    image = QImage(columns, rows, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, columns, rows))
    painter.end()
    # the bits belong to the picture, and without a name it is gone before they are copied
    plain = image.convertToFormat(QImage.Format.Format_RGBA8888)
    pixels = bytes(plain.constBits())
    return size.width(), size.height(), columns, rows, pixels


def file_size(count: int) -> str:
    if count < 1024:
        return f"{count} bytes"
    return f"{count / 1024:,.1f} KB" if count < 1024 * 1024 else f"{count / 1024 / 1024:,.1f} MB"


def facts(side: Picture | None) -> str:
    if side is None:
        return "No picture"
    return f"{side.width:,} × {side.height:,}   {side.kind}   {file_size(side.size)}"


class Canvas(QWidget):
    """Both pictures at the same zoom and position."""

    zoomed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("Picture comparison")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.sides: tuple[Picture | None, Picture | None] = (None, None)
        self.images: tuple[QImage | None, QImage | None] = (None, None)
        self.beside = False
        self.split = 0.5
        # pixels of the screen for one of the picture, or None to fit the window
        self.zoom: float | None = None
        self.offset = QPointF()
        self._drag: tuple[str, QPointF, QPointF] | None = None
        self._small: dict[int, tuple[QSize, QPixmap]] = {}

    def show_sides(self, before: Picture | None, after: Picture | None, keep: bool = False):
        self.sides = (before, after)
        self.images = tuple(
            QImage(s.pixels, s.columns, s.rows, s.columns * 4, QImage.Format.Format_RGBA8888)
            if s
            else None
            for s in self.sides
        )
        self._small.clear()
        self._drag = None
        if not keep:
            self.zoom, self.offset, self.split = None, QPointF(), 0.5
        self.update()
        self.zoomed.emit()

    @property
    def both(self) -> bool:
        return all(self.images)

    def same_shape(self) -> bool:
        """Whether both show the same area, also when one of them is an enlarged version."""
        a, b = self.sides
        if not a or not b:
            return False
        return abs(a.width * b.height - b.width * a.height) <= max(a.width, b.width)

    def set_beside(self, beside: bool):
        self.beside = beside
        self.offset = QPointF()
        self.update()
        self.zoomed.emit()

    # geometry, in the units of the window

    def _areas(self) -> list[tuple[int, QRectF]]:
        """The sides and the areas they are drawn in."""
        whole = QRectF(self.rect())
        if not self.both:
            return [(i, whole) for i, image in enumerate(self.images) if image is not None]
        if not self.beside:
            return [(0, whole), (1, whole)]
        half = whole.width() / 2
        return [(i, QRectF(i * half, 0, half, whole.height())) for i in (0, 1)]

    def _box(self) -> tuple[int, int]:
        shown = [side for side in self.sides if side]
        return max(s.width for s in shown), max(s.height for s in shown)

    def scale(self) -> float:
        """Pixels of the screen for one pixel of the larger picture."""
        if self.zoom is not None:
            return self.zoom
        areas = self._areas()
        if not areas:
            return 1.0
        width, height = self._box()
        ratio, area = self.devicePixelRatioF(), areas[0][1]
        fits = min(
            max(1.0, area.width() - 2 * MARGIN) * ratio / width,
            max(1.0, area.height() - 2 * MARGIN) * ratio / height,
        )
        if fits < 1:
            return fits
        if self._sharp_when_large():
            return min(fits, 4.0)
        return float(min(int(fits), ENLARGE))

    def _sharp_when_large(self) -> bool:
        """Drawn from lines, with more pixels than its size says."""
        return all(side.columns > side.width for side in self.sides if side)

    def target(self, index: int, area: QRectF) -> QRectF:
        """Where a picture goes. Two versions of the same picture cover each other exactly."""
        side = self.sides[index]
        width, height = self._box() if self.same_shape() else (side.width, side.height)
        scale = self.scale() / self.devicePixelRatioF()
        width, height = width * scale, height * scale
        center = area.center() + self.offset
        ratio = self.devicePixelRatioF()
        left, top = center.x() - width / 2, center.y() - height / 2
        return QRectF(round(left * ratio) / ratio, round(top * ratio) / ratio, width, height)

    def _split_at(self) -> float:
        """The slider in the units of the window."""
        rect = self.target(1, self._areas()[1][1])
        left, right = max(0.0, rect.left()), min(float(self.width()), rect.right())
        return left + (right - left) * self.split

    def _slides(self) -> bool:
        return self.both and not self.beside

    def _overflows(self) -> bool:
        return any(
            rect.width() > area.width() + 1 or rect.height() > area.height() + 1
            for i, area in self._areas()
            for rect in (self.target(i, area),)
        )

    # painting

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(C.CODE))
        areas = self._areas()
        if not areas:
            return
        split = self._split_at() if self._slides() else 0.0
        for index, area in areas:
            clip = QRectF(area)
            if self._slides():
                clip = QRectF(0, 0, split, self.height())
                if index:
                    clip = QRectF(split, 0, self.width() - split, self.height())
            painter.save()
            painter.setClipRect(clip)
            self._draw(painter, index, self.target(index, area), clip)
            painter.restore()
        if not self.both:
            return
        if self.beside:
            painter.fillRect(QRectF(self.width() / 2, 0, 1, self.height()), QColor(C.LINE))
        else:
            self._draw_slider(painter, split)
        self._draw_names(painter, split)

    def _draw(self, painter: QPainter, index: int, target: QRectF, clip: QRectF):
        image = self.images[index]
        seen = target.intersected(clip)
        if image is None or seen.isEmpty():
            return
        self._draw_checks(painter, seen, target)
        ratio = self.devicePixelRatioF()
        wanted = QSize(
            max(1, round(target.width() * ratio)), max(1, round(target.height() * ratio))
        )
        if wanted.width() < image.width():
            known = self._small.get(index)
            if known is None or known[0] != wanted:
                small = image.scaled(
                    wanted,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                known = self._small[index] = (wanted, QPixmap.fromImage(small))
            painter.drawPixmap(target, known[1], QRectF(known[1].rect()))
            return
        # only the part on screen, so a large zoom stays fast
        x, y = image.width() / target.width(), image.height() / target.height()
        left = int((seen.left() - target.left()) * x)
        top = int((seen.top() - target.top()) * y)
        right = min(image.width(), int((seen.right() - target.left()) * x) + 1)
        bottom = min(image.height(), int((seen.bottom() - target.top()) * y) + 1)
        source = QRectF(left, top, right - left, bottom - top)
        place = QRectF(
            target.left() + left / x,
            target.top() + top / y,
            source.width() / x,
            source.height() / y,
        )
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._sharp_when_large())
        painter.drawImage(place, image, source)

    @staticmethod
    def _draw_checks(painter: QPainter, seen: QRectF, target: QRectF):
        tile = QPixmap(2 * CHECK, 2 * CHECK)
        tile.fill(QColor(C.PANEL))
        squares = QPainter(tile)
        for x, y in ((0, 0), (CHECK, CHECK)):
            squares.fillRect(x, y, CHECK, CHECK, QColor(C.HOVER))
        squares.end()
        painter.drawTiledPixmap(seen, tile, seen.topLeft() - target.topLeft())

    def _draw_slider(self, painter: QPainter, x: float):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(QRectF(x - 1, 0, 2, self.height()), QColor(C.SIGNAL))
        # near the edge, where it hides nothing of a small picture
        middle = QPointF(x, self.height() - 28)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(C.SIGNAL))
        painter.drawEllipse(middle, 11, 11)
        painter.setPen(
            QPen(QColor(C.ON_SIGNAL), 1.75, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        )
        for way in (-1, 1):
            tip = middle + QPointF(6 * way, 0)
            painter.drawLine(tip, tip + QPointF(-3 * way, -3))
            painter.drawLine(tip, tip + QPointF(-3 * way, 3))

    def _draw_names(self, painter: QPainter, split: float):
        font = self.font()
        font.setPointSizeF(9)
        painter.setFont(font)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = [painter.fontMetrics().horizontalAdvance(name) + 16 for name in ("Before", "After")]
        places = (12.0, self.width() - width[1] - 12.0)
        if self.beside:
            places = (12.0, self.width() / 2 + 12.0)
        for i, name in enumerate(("Before", "After")):
            box = QRectF(places[i], 12, width[i], 22)
            if not self.beside and (box.right() > split if i == 0 else box.left() < split):
                continue
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(C.TIP))
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(QColor(C.ON_TIP))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, name)

    # mouse and keyboard

    def zoom_to(self, scale: float | None, at: QPointF | None = None):
        """Change the zoom and keep the point under the mouse where it is."""
        if not any(self.images):
            return
        old = self.scale()
        if scale is None:
            self.zoom, self.offset = None, QPointF()
        else:
            self.zoom = min(max(scale, ZOOM_LIMITS[0]), ZOOM_LIMITS[1])
            areas = self._areas()
            area = next((a for _, a in areas if at is not None and a.contains(at)), areas[0][1])
            away = (at if at is not None else area.center()) - area.center()
            self.offset = away - (away - self.offset) * (self.zoom / old)
        self._keep_in_view()
        self.update()
        self.zoomed.emit()

    def step(self, direction: int, at: QPointF | None = None):
        old = self.scale()
        new = old * STEP**direction
        # the real size is a stop on the way
        self.zoom_to(1.0 if (old - 1) * (new - 1) < 0 else new, at)

    def _keep_in_view(self):
        areas = self._areas()
        if not areas:
            return
        width = max(self.target(i, area).width() for i, area in areas)
        height = max(self.target(i, area).height() for i, area in areas)
        room = areas[0][1]
        across = max(0.0, (width - room.width()) / 2 + MARGIN) if width > room.width() else 0.0
        down = max(0.0, (height - room.height()) / 2 + MARGIN) if height > room.height() else 0.0
        self.offset = QPointF(
            min(max(self.offset.x(), -across), across), min(max(self.offset.y(), -down), down)
        )

    def _set_split(self, x: float):
        rect = self.target(1, self._areas()[1][1])
        left, right = max(0.0, rect.left()), min(float(self.width()), rect.right())
        self.split = min(max((x - left) / max(1.0, right - left), 0.0), 1.0)
        self.update()

    def _near_slider(self, x: float) -> bool:
        return self._slides() and abs(x - self._split_at()) <= GRAB

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        if steps:
            self.step(steps, event.position())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not any(self.images):
            return
        place = event.position()
        slides = self._near_slider(place.x()) or (self._slides() and not self._overflows())
        self._drag = ("slide" if slides else "move", place, QPointF(self.offset))
        if slides:
            self._set_split(place.x())
        self._show_cursor(place)

    def mouseMoveEvent(self, event):
        place = event.position()
        if self._drag is not None:
            kind, start, offset = self._drag
            if kind == "slide":
                self._set_split(place.x())
            else:
                self.offset = offset + place - start
                self._keep_in_view()
                self.update()
        self._show_cursor(place)

    def mouseReleaseEvent(self, event):
        self._drag = None
        self._show_cursor(event.position())

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.zoom_to(1.0 if self.zoom is None and self.scale() != 1 else None, event.position())

    def _show_cursor(self, place: QPointF):
        sliding = self._drag[0] == "slide" if self._drag else self._near_slider(place.x())
        if sliding:
            self.setCursor(Qt.CursorShape.SplitHCursor)
        elif any(self.images) and self._overflows():
            held = self._drag is not None
            self.setCursor(
                Qt.CursorShape.ClosedHandCursor if held else Qt.CursorShape.OpenHandCursor
            )
        else:
            self.unsetCursor()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self._slides():
            way = 1 if key == Qt.Key.Key_Right else -1
            self.split = min(max(self.split + way * 0.02, 0.0), 1.0)
            self.update()
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.step(1)
        elif key == Qt.Key.Key_Minus:
            self.step(-1)
        elif key == Qt.Key.Key_0:
            self.zoom_to(None)
        elif key == Qt.Key.Key_1:
            self.zoom_to(1.0)
        else:
            super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._keep_in_view()
        self.zoomed.emit()

    def changeEvent(self, event):
        super().changeEvent(event)
        self.update()


class PictureView(QWidget):
    """The page of the comparison for pictures, with what is known about both sides."""

    page_wanted = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pictures = Pictures(None, None)
        self.page = 0
        # one picture over the other instead of two side by side
        self.prefers_slider = False
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        header = QWidget(self)
        header.setObjectName("paneHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(10, 0, 8, 0)
        row.setSpacing(0)
        self.labels: list[QLabel] = []
        self.parts: list[QWidget] = []
        for name, text in (("swatchOld", "Before"), ("swatchNew", "After")):
            swatch, label = QLabel(), QLabel()
            swatch.setFixedSize(8, 8)
            swatch.setObjectName(name)
            label.setObjectName("paneTitle")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setAccessibleName(text)
            side = QWidget(header)
            side.setObjectName("paneSide")
            inner = QHBoxLayout(side)
            inner.setContentsMargins(0, 0, 16, 0)
            inner.setSpacing(0)
            inner.addWidget(swatch)
            inner.addWidget(label)
            row.addWidget(side)
            self.parts.append(side)
            self.labels.append(label)
        self.equal = QLabel("Same pixels")
        self.equal.setObjectName("paneTitle")
        row.addWidget(self.equal)
        row.addStretch(1)
        self.previous = self._button("chevron-left", "Previous", lambda: self._turn(-1))
        self.place = QLabel()
        self.place.setObjectName("paneTitle")
        self.following = self._button("chevron-right", "Next", lambda: self._turn(1))
        self.percent = QLabel()
        self.percent.setObjectName("paneTitle")
        self.percent.setToolTip("Zoom")
        self.fit = self._button("fit", "Fit (0)", lambda: self.canvas.zoom_to(None))
        self.beside = self._button("columns", "Side by side", None)
        self.beside.setCheckable(True)
        self.beside.toggled.connect(self._arrange)
        for part in (self.previous, self.place, self.following):
            row.addWidget(part)
        row.addSpacing(8)
        for part in (self.percent, self.fit, self.beside):
            row.addWidget(part)
        column.addWidget(header)
        self.canvas = Canvas(self)
        self.canvas.zoomed.connect(self._show_zoom)
        column.addWidget(self.canvas, 1)
        self.setFocusProxy(self.canvas)

    def _button(self, icon_name: str, tip: str, slot) -> QToolButton:
        button = QToolButton(self)
        button.setObjectName("ghost")
        button.setIcon(icons.icon(icon_name))
        button.setIconSize(QSize(16, 16))
        button.setToolTip(tip)
        button.setAccessibleName(tip.split(" (")[0])
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if slot is not None:
            button.clicked.connect(slot)
        return button

    def show_pictures(self, pictures: Pictures, page: int = 0):
        turned = page != self.page and pictures.pages == self.pictures.pages and page > 0
        self.pictures, self.page = pictures, page
        before, after = pictures.before, pictures.after
        if pictures.same:
            before = None
        for side, label, part in zip((before, after), self.labels, self.parts, strict=True):
            label.setText(facts(side) if side else "")
            label.setToolTip(side.details if side else "")
            part.setVisible(side is not None)
        self.equal.setVisible(pictures.same_pixels)
        self.canvas.show_sides(before, after, keep=turned)
        both = self.canvas.both
        self.beside.setVisible(both)
        if not turned:
            self._arrange_as_wanted()
        pages = pictures.pages
        for part in (self.previous, self.place, self.following):
            part.setVisible(pages > 1)
        self.place.setText(f"{page + 1} / {pages}")
        self.previous.setEnabled(page > 0)
        self.following.setEnabled(page < pages - 1)

    def _arrange_as_wanted(self):
        slides = self.prefers_slider and self.canvas.same_shape()
        beside = self.canvas.both and not slides
        with QSignalBlocker(self.beside):
            self.beside.setChecked(beside)
        self.canvas.set_beside(beside)

    def prefer_slider(self, slider: bool):
        if slider != self.prefers_slider:
            self.prefers_slider = slider
            self._arrange_as_wanted()

    def clear(self):
        """Give the memory back while something else is shown."""
        if self.pictures.before or self.pictures.after:
            self.show_pictures(Pictures(None, None))

    def _turn(self, way: int):
        page = self.page + way
        if 0 <= page < self.pictures.pages:
            self.page_wanted.emit(page)

    def _arrange(self, beside: bool):
        self.canvas.set_beside(beside)

    def _show_zoom(self):
        self.percent.setText(f"{self.canvas.scale() * 100:.0f} %")
        self.fit.setEnabled(self.canvas.zoom is not None)
