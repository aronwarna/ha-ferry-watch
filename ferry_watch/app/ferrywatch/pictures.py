"""Opening pictures that come from somewhere else."""

from __future__ import annotations

import io
from pathlib import Path

FORMATS = ("PNG", "JPEG", "GIF", "WEBP")


def open_picture(source: bytes | Path):
    """A map service's picture, as a Pillow image. Only the kinds they send are tried. Pillow
    reads forty more, where most of its security holes have been, and it would load them all
    (5 MB, for good) the first time a service sends an error text in place of a picture."""
    from PIL import Image, WebPImagePlugin  # noqa: F401 - importing it makes WebP known

    return Image.open(io.BytesIO(source) if isinstance(source, bytes) else source, formats=FORMATS)
