"""Opens ordinary photos, including the HEIC files iPhones save, which Pillow cannot read by itself."""

from __future__ import annotations

from pathlib import Path

import pi_heif
from PIL import Image, ImageOps

pi_heif.register_heif_opener()

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
#: Formats that blur the edges between colours (MPO: a JPG as many phones write it).
LOSSY = ("JPEG", "MPO", "WEBP", "HEIF")


def open_photo(path: Path) -> Image.Image:
    """The photo, not yet decoded. A HEIC file comes upright already, with its EXIF orientation set to match."""
    return Image.open(path)


def preview_jpg(path: Path, side: int) -> bytes:
    """An upright JPG at most `side` pixels on a side, for browsers that cannot show the file itself."""
    import io

    im = ImageOps.exif_transpose(open_photo(path)).convert("RGB")
    im.thumbnail((side, side), Image.Resampling.BILINEAR)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=90)
    return out.getvalue()
