"""Large photos are analysed without holding the full-size image in memory, and keep their true size and orientation."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from terrax.processing import photo
from terrax.processing.photo import MAX_SIDE, analyze_photo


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
