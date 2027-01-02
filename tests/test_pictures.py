"""Pictures: formats, limits, and how they are shown and compared."""

import struct

import pytest
from conftest import run
from picture_samples import badge, saved, svg
from PySide6.QtCore import QPointF, Qt
from test_commit import make_patch
from test_review_workflow import wait_idle
from test_ui import make_window, ready

from flowcodr import helpers, pictures
from flowcodr.comparison import Comparison, compared
from flowcodr.engine import FileState
from flowcodr.patch import Patch
from flowcodr.pictures import load, load_pair
from flowcodr.pictureview import Canvas, draw_svg

LEFT = Qt.MouseButton.LeftButton
BLUE = (0x3F, 0xDC, 0xF5)


def middle(picture) -> tuple[int, ...]:
    at = (picture.rows // 2 * picture.columns + picture.columns // 2) * 4
    return tuple(picture.pixels[at : at + 3])


@pytest.mark.parametrize(
    "name, form, options",
    [
        ("a.png", "PNG", {}),
        ("a.jpg", "JPEG", {"quality": 95}),
        ("a.bmp", "BMP", {}),
        ("a.gif", "GIF", {}),
        ("a.webp", "WEBP", {"lossless": True}),
        ("a.tif", "TIFF", {}),
        ("a.tga", "TGA", {}),
        ("a.ico", "ICO", {}),
        ("a.qoi", "QOI", {}),
        ("a.pcx", "PCX", {}),
        ("a.dds", "DDS", {}),
        ("a.dds", "DDS", {"pixel_format": "DXT1"}),
        ("a.dds", "DDS", {"pixel_format": "DXT5"}),
        ("a.dds", "DDS", {"pixel_format": "BC3"}),
        ("A.PDF", "PDF", {}),
    ],
)
def test_common_formats_are_read(name, form, options):
    image = badge(64)
    if form in ("JPEG", "PCX", "PDF"):
        image = image.convert("RGB")
    picture = load(saved(image, form, **options), name)
    assert len(picture.pixels) == picture.columns * picture.rows * 4
    assert all(abs(a - b) < 14 for a, b in zip(middle(picture), BLUE, strict=True))


def test_facts_of_a_texture():
    picture = load(saved(badge(64), "DDS", pixel_format="BC3"), "a.dds")
    assert picture.kind == "DDS BC3"
    raw = bytearray(saved(badge(64), "DDS", pixel_format="DXT5"))
    raw[28:32] = struct.pack("<I", 7)
    picture = load(bytes(raw), "a.dds")
    assert (picture.kind, picture.details) == ("DDS DXT5", "7 mipmaps")


def test_pages_of_icons_and_documents():
    icon = saved(badge(64), "ICO", sizes=[(64, 64), (32, 32), (16, 16)])
    assert [load(icon, "a.ico", page).width for page in range(3)] == [64, 32, 16]
    page = badge(80).convert("RGB")
    document = saved(page, "PDF", save_all=True, append_images=[page, page])
    picture = load(document, "a.pdf", 9)
    assert (picture.page, picture.pages) == (2, 3)


def test_wrong_ending_and_unreadable_files():
    assert load(saved(badge(8), "PNG"), "a.jpg").kind == "PNG"
    pair = load_pair(None, b"\0" * 400, ("a.png", "a.png"))
    assert pair.after is None and pair.problem == "Picture could not be read"
    pointer = b"version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 1\n"
    assert load_pair(None, pointer, ("a.png", "a.png")).problem == "Only a Git LFS pointer"
    assert load_pair(None, None, ("a.png", "a.png")) is None


def test_huge_pictures_are_refused_before_they_are_unpacked(monkeypatch):
    monkeypatch.setattr(pictures, "MAX_PIXELS", 1000)
    pair = load_pair(None, saved(badge(64), "PNG"), ("a.png", "a.png"))
    assert pair.problem == "Too large to show, 64 × 64"
    monkeypatch.setattr(pictures, "MAX_PIXELS", 10**6)
    monkeypatch.setattr(pictures, "MAX_SIDE", 16)
    picture = load(saved(badge(64), "PNG"), "a.png")
    assert (picture.width, picture.columns) == (64, 16)


def test_same_pixels_in_another_file():
    small = saved(badge(32), "PNG", optimize=True)
    large = saved(badge(32), "PNG", compress_level=0)
    pair = load_pair(large, small, ("a.png", "a.png"))
    assert pair.same_pixels and not pair.same
    assert not load_pair(small, small, ("a.png", "b.png")).same_pixels


def test_svg_is_drawn_sharp():
    width, height, columns, rows, pixels = draw_svg(svg())
    assert (width, height, columns, rows) == (64, 32, 2048, 1024)
    at = (rows // 2 * columns + columns // 2) * 4
    assert tuple(pixels[at : at + 3]) == BLUE
    with pytest.raises(pictures.Unreadable):
        draw_svg(b"<svg")


def test_a_picture_that_ends_a_helper_is_not_opened_in_the_window(monkeypatch):
    class Crashing:
        def run(self, *_, **__):
            raise helpers.HelperCrashed("gone")

    monkeypatch.setattr(helpers, "_shared", Crashing())
    work = Comparison(FileState("a.png", None), FileState("a.png", saved(badge(8), "PNG")), "a.png")
    rendered = helpers.compare(work)
    assert rendered.picture is None and rendered.remark == "Picture could not be read"
    assert helpers.pictures(work).after is None
    assert compared(work).picture is not None


def art_patch(repo) -> Patch:
    (repo / "art.png").write_bytes(saved(badge(64), "PNG"))
    (repo / "logo.svg").write_bytes(svg())
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "art")
    page = badge(80).convert("RGB")

    def change():
        (repo / "art.png").write_bytes(saved(badge(128, "#ff7088"), "PNG"))
        (repo / "guide.pdf").write_bytes(saved(page, "PDF", save_all=True, append_images=[page]))
        (repo / "logo.svg").write_bytes(svg("#ff7088"))

    return Patch.parse(make_patch(repo, change), "art.patch")


def test_pictures_in_a_patch(qtbot, tmp_path, repo):
    window = make_window(qtbot, tmp_path, repo, art_patch(repo))
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    view, canvas = tab.diff.picture, tab.diff.picture.canvas
    # the document comes before the pictures
    assert tab.current_change().path == "guide.pdf"
    tab.step_file(1)
    wait_idle(qtbot, window)
    assert tab.current_change().path == "art.png"
    assert tab.diff.shows_picture and canvas.both and canvas.beside
    view.prefer_slider(True)
    assert not canvas.beside and not view.beside.isChecked()
    assert view.labels[0].text().startswith("64 × 64   PNG")
    assert not tab.raw_button.isEnabled()
    # an enlarged version covers the old one
    assert canvas.target(0, canvas._areas()[0][1]) == canvas.target(1, canvas._areas()[1][1])
    assert tab._reviewed == {0, 1}

    tab.step_file(-1)
    wait_idle(qtbot, window)
    assert tab.current_change().path == "guide.pdf"
    assert view.place.text() == "1 / 2" and not canvas.both
    qtbot.mouseClick(view.following, LEFT)
    qtbot.waitUntil(lambda: view.place.text() == "2 / 2", timeout=10000)
    assert not view.following.isEnabled()

    tab._select_file(tab.index_of("logo.svg"))
    wait_idle(qtbot, window)
    assert tab.diff.shows_picture and tab.raw_button.isEnabled()
    qtbot.mouseClick(tab.raw_button, LEFT)
    assert not tab.diff.shows_picture
    assert tab.diff.change_count.text() == "1 / 1"
    assert "#ff7088" in tab.diff.right.toPlainText()
    qtbot.mouseClick(tab.raw_button, LEFT)
    assert tab.diff.shows_picture


def test_slider_and_zoom(qtbot):
    pair = load_pair(saved(badge(64), "PNG"), saved(badge(64, "#ff7088"), "PNG"), ("a.png",) * 2)
    canvas = Canvas()
    qtbot.addWidget(canvas)
    canvas.resize(400, 400)
    canvas.show_sides(pair.before, pair.after)
    canvas.show()
    assert canvas.scale() == 5
    left = canvas.grab().toImage()
    qtbot.mouseClick(canvas, LEFT, pos=canvas.rect().center() - QPointF(100, 0).toPoint())
    assert canvas.split < 0.3
    ratio = left.devicePixelRatio()
    place = QPointF(170 * ratio, 200 * ratio).toPoint()
    assert left.pixelColor(place).name() == "#3fdcf5"
    assert canvas.grab().toImage().pixelColor(place).name() == "#ff7088"
    qtbot.keyClick(canvas, Qt.Key.Key_Right)
    assert canvas.split < 0.3
    point = QPointF(120, 150)
    before = canvas.target(0, canvas._areas()[0][1])
    share = (point.x() - before.left()) / before.width()
    canvas.step(3, point)
    after = canvas.target(0, canvas._areas()[0][1])
    assert abs((point.x() - after.left()) / after.width() - share) < 0.01
    qtbot.keyClick(canvas, Qt.Key.Key_0)
    assert canvas.zoom is None
