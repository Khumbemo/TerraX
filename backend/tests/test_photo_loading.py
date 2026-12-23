"""Large photos are analysed without holding the full-size image in memory, and keep their true size and orientation."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from terrax.tools.photo import photo
from terrax.tools.photo.photo import MAX_SIDE, analyze_photo


def _jpeg(path, w, h, orientation=None):
    a = np.zeros((h, w, 3), np.uint8)
    a[:, : w // 4] = (60, 120, 40)  # leaves in the left quarter of the stored image
    a[:, w // 4 :] = (140, 110, 80)
    ex = Image.Exif()
    if orientation:
        ex[0x0112] = orientation
    Image.fromarray(a).save(path, quality=95, exif=ex)
    return path


def test_large_jpeg_is_decoded_at_reduced_scale(tmp_path, monkeypatch):
    sizes = []
    real = Image.Image.load

    def load(self):
        out = real(self)
        sizes.append(self.size)
        return out

    path = _jpeg(tmp_path / "big.jpg", 6000, 4000)
    monkeypatch.setattr(Image.Image, "load", load)
    p = analyze_photo(path, "big.jpg")
    assert (p["width"], p["height"], p["aw"], p["ah"]) == (6000, 4000, MAX_SIDE, 683)
    # libjpeg scales by 1/2, 1/4 or 1/8, keeping at least the analysis size: 6000 × 4000 decodes at 1/4 (1500 × 1000),
    # never the full 24 megapixels.
    assert sizes and (6000, 4000) not in sizes and (1500, 1000) in sizes
    assert p["vegetationFraction"] == pytest.approx(0.25, abs=0.005)


def test_rotated_large_jpeg_keeps_its_upright_size(tmp_path):
    p = analyze_photo(_jpeg(tmp_path / "turned.jpg", 4000, 2000, orientation=6), "turned.jpg")  # 6 = rotate 90° clockwise to view
    assert (p["width"], p["height"]) == (2000, 4000)
    assert p["_rgba"].shape[:2] == (MAX_SIDE, 512) == (p["ah"], p["aw"])
    leaves = p["_mask"].mean(axis=1)  # the stored left quarter is now the top quarter
    assert leaves[: MAX_SIDE // 4 - 4].min() == 1 and leaves[MAX_SIDE // 4 + 4 :].max() == 0


def test_palette_png_with_transparency(tmp_path):
    im = Image.new("P", (1600, 800))
    im.putpalette([60, 120, 40, 140, 110, 80, 0, 0, 0] + [0] * 759)
    a = np.ones((800, 1600), np.uint8)
    a[:, :400] = 0
    a[:, 1200:] = 2  # transparent index
    im.putdata(a.ravel().tolist())
    im.save(tmp_path / "pal.png", transparency=2)
    p = analyze_photo(tmp_path / "pal.png", "pal.png")
    assert (p["width"], p["aw"]) == (1600, MAX_SIDE)
    assert p["vegetationFraction"] == pytest.approx(1 / 3, abs=0.005)  # leaves are a third of the opaque pixels


def test_undecodable_file(tmp_path):
    (tmp_path / "x.jpg").write_bytes(b"not an image")
    with pytest.raises(ValueError, match="could not be decoded"):
        photo.analyze_photo(tmp_path / "x.jpg", "x.jpg")


def _png_raw(path, w, h, depth, colour, rows=None):
    """A PNG written by hand: Pillow cannot save 16-bit colour, and a header alone is enough to declare a huge size."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    idat = chunk(b"IDAT", zlib.compress(b"".join(b"\x00" + r for r in rows))) if rows is not None else b""
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, colour, 0, 0, 0)) + idat + chunk(b"IEND", b""))
    return path


def test_sixteen_bit_grey_png_is_scaled_not_clipped(tmp_path):
    g = np.linspace(0, 65535, 64 * 64).reshape(64, 64).astype(">u2")
    p = analyze_photo(_png_raw(tmp_path / "g16.png", 64, 64, 16, 0, [r.tobytes() for r in g]), "g16.png")
    # Clipping at 255 made almost every pixel white (mean about 255); scaled, the ramp averages half of 255.
    assert p["brightness"]["mean"] == pytest.approx(np.rint(g / 257).mean(), abs=1e-9) == pytest.approx(127.5, abs=0.1)


def test_sixteen_bit_colour_png_keeps_its_colours(tmp_path):
    rows = [np.array([[60, 120, 40]] * 8, dtype=">u2").ravel().__mul__(257).astype(">u2").tobytes()] * 8
    p = analyze_photo(_png_raw(tmp_path / "rgb16.png", 8, 8, 16, 2, rows), "rgb16.png")
    assert (p["channels"]["r"]["mean"], p["channels"]["g"]["mean"], p["channels"]["b"]["mean"]) == (60, 120, 40)


def test_too_many_pixels_says_so(tmp_path):
    path = _png_raw(tmp_path / "huge.png", 15000, 13000, 8, 2)  # 195 megapixels declared in the header
    with pytest.raises(ValueError, match=r"huge.png is 195 megapixels, which is more than the 179 megapixels TerraX opens"):
        analyze_photo(path, "huge.png")
