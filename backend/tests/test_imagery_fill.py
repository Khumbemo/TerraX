"""Zero-filled edges without a declared no-data value are not counted as real pixels."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from terrax.processing.rio import Raster
from terrax.tools.raster.rasterset import dataset

ORDER = ["blue", "green", "red", "nir", "swir1", "swir2"]
BANDS = {k: i for i, k in enumerate(ORDER)}
DN = {"blue": 300, "green": 600, "red": 300, "nir": 4000, "swir1": 1800, "swir2": 800}  # forest, reflectance × 10,000


def _tif(path, edit, nodata=None):
    with rasterio.open(path, "w", driver="GTiff", width=100, height=100, count=6, dtype="uint16", crs="EPSG:32646", transform=from_origin(500000, 2800000, 10, 10), nodata=nodata) as d:
        for i, k in enumerate(ORDER):
            a = np.full((100, 100), DN[k], dtype="uint16")
            edit(k, a)
            d.write(a, i + 1)
    return Raster(path, path.name)


def _top_rows_zero(_k, a):
    a[:30] = 0  # 3,000 fill pixels in every band


@pytest.mark.parametrize(("index", "value"), [("evi", 2.5 * 0.37 / (0.40 + 6 * 0.03 - 7.5 * 0.03 + 1)), ("savi", 1.5 * 0.37 / 0.93), ("ndvi", 0.37 / 0.43)])
def test_undeclared_fill_is_no_data(tmp_path, index, value):
    ds, _ = dataset(_tif(tmp_path / "f.tif", _top_rows_zero), {"mode": "index", "index": index, "bands": BANDS})
    assert ds["validPixels"] == 7000  # EVI and SAVI counted all 10,000, the fill as 0
    assert ds["stats"]["mean"] == pytest.approx(value, abs=1e-3)
    if index != "ndvi":  # NDVI's 0/0 was already empty
        assert any(h.startswith("3,000 pixels (30.0 %) have every band the index uses at exactly 0") for h in ds["hints"])


def test_one_zero_band_is_still_data(tmp_path):
    def red_zero(k, a):
        if k == "red":
            a[:30] = 0  # red 0 with other bands normal is a value, not fill

    ds, _ = dataset(_tif(tmp_path / "r.tif", red_zero), {"mode": "index", "index": "evi", "bands": BANDS})
    assert ds["validPixels"] == 10000 and not any("exactly 0" in h for h in ds["hints"])


def test_declared_no_data_unchanged(tmp_path):
    ds, _ = dataset(_tif(tmp_path / "n.tif", _top_rows_zero, nodata=0), {"mode": "index", "index": "evi", "bands": BANDS})
    assert ds["validPixels"] == 7000
