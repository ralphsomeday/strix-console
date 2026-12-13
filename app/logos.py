"""Workspace logos: accept PNG, JPEG or WebP up to 1 MB and store a re-encoded PNG of at most 256 px.
Re-encoding drops metadata and anything hidden in the original file; SVG is never accepted because it can carry script."""
import io
from PIL import Image

MAX_BYTES = 1024 * 1024
MAX_PIXELS = 25_000_000  # refuse decompression bombs before decoding
SIDE = 256
FORMATS = {"PNG", "JPEG", "WEBP"}


class LogoError(ValueError):
    pass


def normalise(data: bytes) -> bytes:
    try:
        image = Image.open(io.BytesIO(data))
        if image.format not in FORMATS:
            raise LogoError("Upload a PNG, JPEG or WebP image")
        if image.width * image.height > MAX_PIXELS:
            raise LogoError("This image is too large; use one under 5000 × 5000 pixels")
        image.load()
    except LogoError:
        raise
    except Exception:
        raise LogoError("Upload a PNG, JPEG or WebP image")
    image = image.convert("RGBA")
    image.thumbnail((SIDE, SIDE))
    out = io.BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()
