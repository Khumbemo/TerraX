"""dB files whose edges were written as 0 without a declared no-data value."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from terrax.processing.radar import analyze_radar
from terrax.processing.rio import Raster


def _db_pair(seed, shape=(200, 200)):
    rng = np.random.default_rng(seed)
    vv = 10 * np.log10(10 ** (-10 / 10) * rng.gamma(4.4, 1 / 4.4, shape))
    vh = 10 * np.log10(10 ** (-16 / 10) * rng.gamma(4.4, 1 / 4.4, shape))
    return vv, vh


def _tif(path, vv, vh):
    with rasterio.open(path, "w", driver="GTiff", width=vv.shape[1], height=vv.shape[0], count=2, dtype="float32", crs="EPSG:32646", transform=from_origin(500000, 2800000, 10, 10)) as d:
        d.write(vv.astype("float32"), 1)
        d.write(vh.astype("float32"), 2)
    return Raster(path, path.name)


def test_zero_filled_edge_is_no_data(tmp_path):
    vv, vh = _db_pair(1)
    vv[:50], vh[:50] = 0, 0  # a quarter of the image is fill
    res = analyze_radar([_tif(tmp_path / "fill.tif", vv, vh)], 0, 1)
    d = res["dates"][0]
    assert d["vv"]["n"] == 150 * 200  # the fill was counted as 10,000 pixels of 0 dB
    assert d["vv"]["median"] == pytest.approx(-10, abs=0.1) and d["vv"]["max"] < -3
    assert any(n.startswith("Fill: fill.tif: 10,000 pixels had VV and VH both exactly 0 dB") for n in res["notes"])


def test_fill_does_not_become_a_decrease(tmp_path):
    vv, vh = _db_pair(2)
    later_vv, later_vh = _db_pair(3)
    vv[:50], vh[:50] = 0, 0  # the earlier image has no data on top; the later one does
    res = analyze_radar([_tif(tmp_path / "b.tif", vv, vh), _tif(tmp_path / "a.tif", later_vv, later_vh)], 0, 1)
    assert res["change"]["share"]["1"] < 0.005  # was 26 % "decrease" from 0 dB to −16 dB


def test_zero_db_in_one_band_is_a_value(tmp_path):
    vv, vh = _db_pair(4)
    vv[:50] = 0  # 0 dB VV alone (a bright target) is possible backscatter
    res = analyze_radar([_tif(tmp_path / "one.tif", vv, vh)], 0, 1)
    assert res["dates"][0]["vv"]["n"] == 200 * 200 and not any(n.startswith("Fill") for n in res["notes"])
