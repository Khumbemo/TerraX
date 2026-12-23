"""Elevation files whose holes were filled with zeros: the zeros cannot be told from real heights for certain, so the
result carries a warning when 0 stands alone, far below every other height."""

from __future__ import annotations

import numpy as np
import pytest
from rasterio.transform import from_origin

from tests.test_file_forms import tif as write
from tests.test_file_forms import upload
from tests.test_tools import run

COLS = np.meshgrid(np.arange(200), np.arange(200))[0]
SLOPE = np.tan(np.radians(10)) * 30


def tif(path, a):
    return write(path, a, "EPSG:32646", from_origin(410_000, 2_840_000, 30, 30))


def dem(client, tmp_path, base, hole=True):
    a = (base + COLS * SLOPE).astype("float32")
    if hole:
        a[60:72, 60:72] = 0
    return upload(client, tif(tmp_path / "dem.tif", a))


@pytest.mark.parametrize("job", ["terrain", "hydrology", "contours"])
def test_zeros_far_below_every_height_are_pointed_out(client, tmp_path, job):
    res = run(client, job, {"dem": dem(client, tmp_path, 800)}, {})
    notes = str(res)
    assert "are exactly 0 m, while every other height is at least 800 m" in notes


def test_a_coast_has_real_zeros(client, tmp_path):
    a = np.maximum(COLS * SLOPE - 100, 0).astype("float32")
    res = run(client, "terrain", {"dem": upload(client, tif(tmp_path / "coast.tif", a))}, {})
    assert "are exactly 0 m" not in str(res)


def test_no_zeros_no_warning(client, tmp_path):
    res = run(client, "terrain", {"dem": dem(client, tmp_path, 800, hole=False)}, {})
    assert "are exactly 0 m" not in str(res)
