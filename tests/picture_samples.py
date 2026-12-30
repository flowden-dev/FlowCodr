"""Pictures for tests and for the documentation, drawn from scratch."""

import io

from PIL import Image, ImageDraw


def badge(size=256, color="#3fdcf5", hole=False) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    edge = size // 16
    pen.rounded_rectangle((edge, edge, size - edge, size - edge), size // 5, "#24262c")
    pen.ellipse((size // 4, size // 4, size * 3 // 4, size * 3 // 4), color)
    if hole:
        pen.ellipse([size * n // 8 for n in (3, 3, 5, 5)], "#24262c")
    return image


def saved(image: Image.Image, form: str, **options) -> bytes:
    stream = io.BytesIO()
    image.save(stream, form, **options)
    return stream.getvalue()


def svg(color="#3fdcf5") -> bytes:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="32">\n'
        f'<rect width="64" height="32" rx="6" fill="{color}"/>\n</svg>\n'
    ).encode()
