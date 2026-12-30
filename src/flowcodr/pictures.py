"""Pictures of both sides of a file as plain pixels. Runs in a helper process, so no Qt here."""

from __future__ import annotations

import io
import logging
import struct
import threading
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

# what Pillow may open, by ending. Formats that start other programs, such as EPS, stay out
FORMATS = {
    **dict.fromkeys((".png", ".apng"), "PNG"),
    **dict.fromkeys((".jpg", ".jpeg", ".jpe", ".jfif"), "JPEG"),
    **dict.fromkeys((".bmp", ".dib"), "BMP"),
    **dict.fromkeys((".tif", ".tiff"), "TIFF"),
    **dict.fromkeys((".ppm", ".pgm", ".pbm", ".pnm"), "PPM"),
    **dict.fromkeys((".jp2", ".j2k"), "JPEG2000"),
    ".gif": "GIF",
    ".ico": "ICO",
    ".cur": "CUR",
    ".icns": "ICNS",
    ".webp": "WEBP",
    ".avif": "AVIF",
    ".tga": "TGA",
    ".dds": "DDS",
    ".blp": "BLP",
    ".psd": "PSD",
    ".pcx": "PCX",
    ".qoi": "QOI",
    ".sgi": "SGI",
    ".xbm": "XBM",
    ".xpm": "XPM",
}
# pictures often carry the wrong ending, so these are tried by content afterwards
KNOWN_BY_CONTENT = ("PNG", "JPEG", "GIF", "BMP", "WEBP", "TIFF", "DDS", "ICO", "PSD")
SUFFIXES = (*FORMATS, ".svg", ".pdf")
# formats whose frames are pages. In a PSD they would be layers
PAGED = ("GIF", "PNG", "WEBP", "TIFF", "AVIF")
MAX_PIXELS = 8192 * 8192
MAX_SIDE = 4096
PDF_SCALE = 2.0
DXGI = {
    2: "RGBA32F",
    10: "RGBA16F",
    28: "RGBA8",
    29: "RGBA8 sRGB",
    70: "BC1",
    71: "BC1",
    72: "BC1 sRGB",
    73: "BC2",
    74: "BC2",
    75: "BC2 sRGB",
    76: "BC3",
    77: "BC3",
    78: "BC3 sRGB",
    79: "BC4",
    80: "BC4",
    81: "BC4 signed",
    82: "BC5",
    83: "BC5",
    84: "BC5 signed",
    87: "BGRA8",
    91: "BGRA8 sRGB",
    94: "BC6H",
    95: "BC6H",
    96: "BC6H signed",
    97: "BC7",
    98: "BC7",
    99: "BC7 sRGB",
}
# pdfium must not be used by two threads at once
_pdf_lock = threading.Lock()


class Unreadable(Exception):
    """Why there is no picture, in a few words."""


@dataclass(frozen=True)
class Picture:
    """One page of a picture. `width` and `height` are its real size, the pixels may differ."""

    width: int
    height: int
    kind: str
    columns: int = 0
    rows: int = 0
    pixels: bytes = b""
    # an SVG is drawn in the window, which has a renderer for it
    vector: bytes = b""
    page: int = 0
    pages: int = 1
    details: str = ""
    # of the file
    size: int = 0


@dataclass(frozen=True)
class Pictures:
    before: Picture | None
    after: Picture | None
    # the file did not change at all, or only something else than its pixels
    same: bool = False
    problem: str = ""

    @property
    def same_pixels(self) -> bool:
        a, b = self.before, self.after
        if a is None or b is None or self.same:
            return False
        return (a.columns, a.rows, a.pages) == (b.columns, b.rows, b.pages) and a.pixels == b.pixels

    @property
    def pages(self) -> int:
        return max((side.pages for side in (self.before, self.after) if side), default=1)

    @property
    def weight(self) -> int:
        """Roughly how many bytes it takes."""
        return sum(side.columns * side.rows * 4 for side in (self.before, self.after) if side)


def suffix(path: str) -> str:
    return PurePosixPath(path).suffix.casefold()


def is_picture(path: str) -> bool:
    return suffix(path) in SUFFIXES


def load_pair(
    before: bytes | None, after: bytes | None, paths: tuple[str, str], page: int = 0
) -> Pictures | None:
    """Both sides, or None when neither of them is a picture that can be shown."""
    shown: list[Picture | None] = []
    problems = []
    same = before == after
    for content, path in ((before, paths[0]), (after, paths[1])):
        if not content:
            shown.append(None)
            continue
        if same and shown and shown[0] is not None:
            shown.append(shown[0])
            continue
        try:
            shown.append(replace(load(content, path, page), size=len(content)))
        except Exception as exc:
            logging.getLogger("flowcodr").info("Picture %s: %s", path, exc)
            shown.append(None)
            reason = str(exc) if isinstance(exc, Unreadable) else "Picture could not be read"
            problems.append(reason)
    if not any(shown):
        return Pictures(None, None, False, problems[0]) if problems else None
    return Pictures(shown[0], shown[1], same, problems[0] if problems else "")


def load(content: bytes, path: str, page: int = 0) -> Picture:
    kind = suffix(path)
    if content.startswith(b"version https://git-lfs"):
        raise Unreadable("Only a Git LFS pointer")
    if kind == ".svg":
        return Picture(0, 0, "SVG", vector=content)
    if kind == ".pdf":
        return _pdf(content, page)
    return _raster(content, kind, page)


def _raster(content: bytes, kind: str, page: int) -> Picture:
    from PIL import Image, ImageOps, UnidentifiedImageError

    # the limit below is the one that counts
    Image.MAX_IMAGE_PIXELS = None
    own = FORMATS[kind]
    try:
        try:
            image = Image.open(io.BytesIO(content), formats=(own,))
        except (UnidentifiedImageError, SyntaxError):
            image = Image.open(io.BytesIO(content), formats=KNOWN_BY_CONTENT)
    except UnidentifiedImageError:
        raise Unreadable("Picture could not be read") from None
    form = image.format or own
    pages, details = 1, ""
    if form == "ICO":
        sizes = sorted(image.ico.sizes(), reverse=True)
        pages = len(sizes)
        page = min(page, pages - 1)
        _bounded(sizes[page])
        image = image.ico.getimage(sizes[page])
        details = f"{pages} sizes" if pages > 1 else ""
    elif form in PAGED:
        pages = max(1, getattr(image, "n_frames", 1))
        page = min(page, pages - 1)
        if page:
            image.seek(page)
        details = f"{pages} {'pages' if form == 'TIFF' else 'frames'}" if pages > 1 else ""
    else:
        page = 0
    _bounded(image.size)
    label = form
    if form == "DDS":
        label, details = _dds(content)
    if form == "JPEG":
        image = ImageOps.exif_transpose(image)
    size = image.size
    image = _plain(image)
    if max(size) > MAX_SIDE:
        image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.BOX)
    return Picture(
        *size, label, *image.size, image.tobytes(), page=page, pages=pages, details=details
    )


def _bounded(size: tuple[int, int]):
    if size[0] * size[1] > MAX_PIXELS:
        raise Unreadable(f"Too large to show, {size[0]:,} × {size[1]:,}")


def _plain(image):
    """Eight bits for red, green, blue and alpha."""
    if image.mode in ("F", "I") or image.mode.startswith("I;16"):
        image = image.convert("F")
        low, high = image.getextrema()
        # 16 bit pictures keep their brightness, others are stretched
        if 0 <= low and 255 < high <= 65535:
            low, high = 0.0, 65535.0
        scale = 255.0 / ((high - low) or 1.0)
        image = image.point(lambda value: value * scale - low * scale).convert("L")
    return image.convert("RGBA")


def _dds(content: bytes) -> tuple[str, str]:
    """The pixel format and the mipmaps, from the header."""
    mipmaps, name = 0, ""
    if len(content) >= 128:
        (mipmaps,) = struct.unpack_from("<I", content, 28)
        flags, code, bits = struct.unpack_from("<I4sI", content, 80)
        if flags & 4 and code == b"DX10" and len(content) >= 132:
            (number,) = struct.unpack_from("<I", content, 128)
            name = DXGI.get(number, f"DXGI {number}")
        elif flags & 4:
            name = code.decode("ascii", "replace").strip("\0 ")
        else:
            name = f"{bits} bit"
    return f"DDS {name}".strip(), f"{mipmaps} mipmaps" if mipmaps > 1 else ""


def _pdf(content: bytes, page: int) -> Picture:
    import pypdfium2

    with _pdf_lock:
        try:
            document = pypdfium2.PdfDocument(content)
        except pypdfium2.PdfiumError as exc:
            locked = "password" in str(exc).casefold()
            raise Unreadable(
                "PDF needs a password" if locked else "PDF could not be read"
            ) from None
        try:
            pages = len(document)
            if not pages:
                raise Unreadable("PDF without pages")
            page = min(page, pages - 1)
            sheet = document[page]
            # points are 1/72 inch, the screen counts 96 to an inch
            width, height = (max(1, round(side * 96 / 72)) for side in sheet.get_size())
            scale = min(PDF_SCALE, MAX_SIDE / max(width, height))
            image = sheet.render(scale=scale * 96 / 72).to_pil().convert("RGBA")
        finally:
            document.close()
    details = f"{pages} pages" if pages > 1 else ""
    return Picture(
        width, height, "PDF", *image.size, image.tobytes(), page=page, pages=pages, details=details
    )


def drawn(pictures: Pictures, draw) -> Pictures:
    """Fill in the pictures that only the window can draw. `draw` turns an SVG into a size, the
    columns, the rows and the pixels."""
    sides: list[Picture | None] = []
    problem = pictures.problem
    for side in (pictures.before, pictures.after):
        if side is None or not side.vector:
            sides.append(side)
            continue
        try:
            width, height, columns, rows, pixels = draw(side.vector)
        except Unreadable as exc:
            problem = str(exc)
            sides.append(None)
            continue
        sides.append(
            replace(
                side,
                width=width,
                height=height,
                columns=columns,
                rows=rows,
                pixels=pixels,
                vector=b"",
            )
        )
    return Pictures(sides[0], sides[1], pictures.same, problem)
