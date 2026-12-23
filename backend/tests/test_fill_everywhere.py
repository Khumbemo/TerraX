"""Zero-filled edges without a declared no-data value, in the readers that the Radar and index fixes did not cover."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from terrax.processing.landcover import RadarInput
from terrax.processing.radar import linear_pair
from terrax.processing.rio import Raster
from terrax.tools.raster.rasterset import dataset
from tests.test_water import _tif, run


def _river_db(seed=4):
    """Sentinel-1-like VV in dB at 10 m: land −10 dB, a river in columns 40–49 at −23 dB (10 ha), with speckle."""
    mean = np.full((100, 100), 0.1)
    mean[:, 40:50] = 0.005
    vv = 10 * np.log10(mean * np.random.default_rng(seed).gamma(4.4, 1 / 4.4, mean.shape))
    return vv, vv - 6


def test_water_radar_ignores_zero_filled_edge(client, tmp_path):
    vv, vh = _river_db()
    declared = [vv.copy(), vh.copy()]
    for a in declared:
        a[:25] = np.nan  # the top quarter declared as no data: 7.5 ha of river remain
    vv[:25], vh[:25] = 0, 0  # the same edge written as 0 dB without a declared no-data value
    ref = run(client, "water", {"a": _tif(tmp_path, client, "declared.tif", declared, 10)}, {"mode": "radar"})["result"]
    got = run(client, "water", {"a": _tif(tmp_path, client, "zero.tif", [vv, vh], 10, nodata=None)}, {"mode": "radar"})["result"]
    by = lambda r: {c["label"]: c["ha"] for c in r["summary"]["classes"]}
    assert by(ref)["Water"] == pytest.approx(7.5, rel=0.02)
    # Was 6.48 ha water and 25 ha more land, with the threshold pulled from −15.5 to −18 dB by the bright 0 dB block.
    assert by(got) == pytest.approx(by(ref)) and got["threshold"] == pytest.approx(ref["threshold"])
    assert got["summary"]["observedPixels"] == 7500
    assert any("2,500 pixels with every band exactly 0 dB were fill" in n for n in got["notes"])


def test_land_cover_radar_rows_drop_db_fill(tmp_path):
    vv, vh = _river_db()
    vv[:10], vh[:10] = 0, 0
    vv[10:20] = 0  # 0 dB in VV alone is a (bright) value
    p = tmp_path / "s1.tif"
    with rasterio.open(p, "w", driver="GTiff", width=100, height=100, count=2, dtype="float32", crs="EPSG:32646", transform=from_origin(500000, 2800000, 10, 10)) as d:
        d.write(vv.astype("float32"), 1)
        d.write(vh.astype("float32"), 2)
    vv_db, vh_db, _ratio = RadarInput(Raster(p, "s1.tif"), 0, 1, "db").rows(0, 100)
    assert np.isnan(vv_db[:10]).all() and np.isnan(vh_db[:10]).all()
    assert np.isfinite(vv_db[10:]).all() and vv_db[10:20] == pytest.approx(0, abs=1e-6)


def test_linear_pair_counts_fill_only_in_db():
    zeros = np.zeros((2, 2))
    assert linear_pair(zeros, zeros, "db")[2] == 4 and np.isnan(linear_pair(zeros, zeros, "db")[0]).all()
    assert linear_pair(zeros, zeros, "linear")[2] == 0  # power 0 is already no data in to_linear


def _bands(path, nodata=None, count=4, fill=True):
    with rasterio.open(path, "w", driver="GTiff", width=100, height=100, count=count, dtype="uint16", crs="EPSG:32646", transform=from_origin(500000, 2800000, 10, 10), nodata=nodata) as d:
        for i in range(count):
            a = np.full((100, 100), 1000 * (i + 1), dtype="uint16")
            if fill:
                a[:30] = 0
            d.write(a, i + 1)
    return Raster(path, path.name)


def test_band_view_drops_fill_of_multiband_files(tmp_path):
    ds, _ = dataset(_bands(tmp_path / "m.tif"), {"mode": "band", "band": 3})
    assert ds["validPixels"] == 7000 and ds["stats"]["mean"] == pytest.approx(4000)  # was 10,000 and 2,800
    assert any(h.startswith("3,000 pixels (30.0 %) have every band at exactly 0") for h in ds["hints"])


def test_band_view_keeps_zeros_of_a_single_band(tmp_path):
    ds, _ = dataset(_bands(tmp_path / "one.tif", count=1), {"mode": "band", "band": 0})
    assert ds["validPixels"] == 10000  # a single band at 0 may be a value (sea level, NDVI 0)
