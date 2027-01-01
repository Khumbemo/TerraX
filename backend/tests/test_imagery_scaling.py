"""Known-answer tests: spectral indices of Sentinel-2 GeoTIFFs with ESA's 2022 offset (reflectance = (DN − 1000) / 10,000)."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from terrax.processing.indices import OffsetUnknown
from terrax.processing.rio import Raster
from terrax.tools.raster.rasterset import analyze_breaks, analyze_stack, dataset

ORDER = ["blue", "green", "red", "nir", "swir1", "swir2"]
BANDS = {k: i for i, k in enumerate(ORDER)}
FOREST = {"blue": 0.03, "green": 0.06, "red": 0.03, "nir": 0.40, "swir1": 0.18, "swir2": 0.08}
WATER = {"blue": 0.06, "green": 0.05, "red": 0.03, "nir": 0.01, "swir1": 0.005, "swir2": 0.004}  # the dark surface that shows the offset
H, W, FOREST_COLS = 60, 60, 45


def _tif(path, to_dn, rng=None):
    with rasterio.open(path, "w", driver="GTiff", width=W, height=H, count=6, dtype="uint16", crs="EPSG:32646", transform=from_origin(500000, 2800000, 10, 10)) as d:
        for i, k in enumerate(ORDER):
            a = np.empty((H, W))
            a[:, :FOREST_COLS], a[:, FOREST_COLS:] = FOREST[k], WATER[k]
            if rng is not None:
                a *= 1 + rng.normal(0, 0.02, a.shape)
            d.write(np.rint(to_dn(a)).astype("uint16"), i + 1)
    return Raster(path, path.name)


def _index(r, index):
    ds, _ = dataset(r, {"mode": "index", "index": index, "bands": BANDS})
    return ds


TRUE = {
    "ndvi": lambda b: (b["nir"] - b["red"]) / (b["nir"] + b["red"]),
    "evi": lambda b: 2.5 * (b["nir"] - b["red"]) / (b["nir"] + 6 * b["red"] - 7.5 * b["blue"] + 1),
    "savi": lambda b: 1.5 * (b["nir"] - b["red"]) / (b["nir"] + b["red"] + 0.5),
    "ndwi": lambda b: (b["green"] - b["nir"]) / (b["green"] + b["nir"]),
    "nbr": lambda b: (b["nir"] - b["swir2"]) / (b["nir"] + b["swir2"]),
}


@pytest.mark.parametrize("offset", [0, 1000])
@pytest.mark.parametrize("index", sorted(TRUE))
def test_indices_are_exact_with_or_without_the_offset(tmp_path, index, offset):
    ds = _index(_tif(tmp_path / "s2.tif", lambda a: a * 10_000 + offset), index)
    # 45 of 60 columns are forest, so the median is the forest value; water gives the other end of the range.
    assert ds["stats"]["median"] == pytest.approx(TRUE[index](FOREST), abs=2e-3)
    water = TRUE[index](WATER)
    assert min(ds["stats"]["min"], ds["stats"]["max"], key=lambda v: abs(v - water)) == pytest.approx(water, abs=5e-3)
    if offset:
        assert any("processing-baseline offset" in h for h in ds["hints"])


def test_series_across_the_2022_change_shows_no_false_drop(tmp_path):
    before = _tif(tmp_path / "S2_2021-06-01.tif", lambda a: a * 10_000)
    after = _tif(tmp_path / "S2_2023-06-01.tif", lambda a: a * 10_000 + 1000)
    s = analyze_stack([before, after], "ndvi", BANDS)
    assert s["rows"][0]["mean"] == pytest.approx(s["rows"][1]["mean"], abs=1e-3)  # was 0.52 → 0.42 without the offset removed
    assert any("S2_2021-06-01.tif: Sentinel-2 without the 2022 offset; S2_2023-06-01.tif: Sentinel-2 with the 2022 offset removed" in n for n in s["notes"])


def test_unchanged_forest_is_not_mapped_as_disturbed(tmp_path):
    rng = np.random.default_rng(0)
    rasters = [_tif(tmp_path / f"S2_{y}-06-01.tif", lambda a, y=y: a * 10_000 + (1000 if y >= 2022 else 0), rng) for y in range(2019, 2025)]
    b = analyze_breaks(rasters, "ndvi", BANDS, None, None, 0.15, "single", 3)
    assert b["disturbedPixels"] == 0  # was every forest pixel (2,700 of 3,600)


#: Dry, bare ground (reflectance): no vegetation, water or shadow, so it fits both formats.
DRY = {"blue": 0.12, "green": 0.16, "red": 0.21, "nir": 0.28, "swir1": 0.34, "swir2": 0.30}


def _flat(path, cover: dict, added: int) -> Raster:
    with rasterio.open(path, "w", driver="GTiff", width=W, height=H, count=6, dtype="uint16", crs="EPSG:32646", transform=from_origin(500000, 2800000, 10, 10)) as d:
        for i, k in enumerate(ORDER):
            d.write(np.full((H, W), round(cover[k] * 10_000 + added), dtype="uint16"), i + 1)
    return Raster(path, path.name)


def test_undecidable_offset_is_asked_about_in_a_series(tmp_path):
    # Dry ground alone has no vegetation, water or shadow: whether 1000 was added cannot be told, and no value is assumed.
    other = _tif(tmp_path / "S2_2021-06-01.tif", lambda a: a * 10_000)
    dry = _flat(tmp_path / "S2_2023-06-01.tif", DRY, 1000)
    with pytest.raises(OffsetUnknown, match=r"S2_2023-06-01\.tif") as e:
        analyze_stack([other, dry], "ndvi", BANDS)
    assert e.value.images == [dry]
    dry.s2_offset = "added"
    row = analyze_stack([other, dry], "ndvi", BANDS)["rows"][1]
    assert row["mean"] == pytest.approx((DRY["nir"] - DRY["red"]) / (DRY["nir"] + DRY["red"]), abs=2e-3)


@pytest.mark.parametrize(("name", "added"), [("S2_2023-06-01.tif", 1000), ("S2_2020-06-01.tif", 0)])
def test_forest_alone_is_read_right_in_a_series(tmp_path, name, added):
    # No water or shadow either, but the red of its leaves tells the two formats apart.
    other = _tif(tmp_path / "S2_2021-06-01.tif", lambda a: a * 10_000)
    s = analyze_stack([other, _flat(tmp_path / name, FOREST, added)], "ndvi", BANDS)  # asks nothing
    row = next(r for r in s["rows"] if r["filename"] == name)
    assert row["mean"] == pytest.approx((FOREST["nir"] - FOREST["red"]) / (FOREST["nir"] + FOREST["red"]), abs=2e-3)
