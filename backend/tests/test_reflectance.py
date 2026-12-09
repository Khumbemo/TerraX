"""Band values stored as digital numbers are turned into reflectance before indices are computed."""

import numpy as np
import pytest

from tests.test_tools import run

# True surface reflectance of one vegetated pixel. NDVI = (0.30 − 0.05) / (0.30 + 0.05) = 0.7143;
# EVI = 2.5 × 0.25 / (0.30 + 6 × 0.05 − 7.5 × 0.03 + 1) = 0.4545.
BLUE, RED, NIR = 0.03, 0.05, 0.30
NDVI, EVI = 0.25 / 0.35, 0.625 / 1.375


def landsat_dn(rho):
    """USGS Landsat Collection 2 Level-2: reflectance = DN × 0.0000275 − 0.2."""
    return np.round((np.asarray(rho) + 0.2) / 0.0000275)


def _tif(path, bands, dtype="uint16", nodata=0):
    import rasterio
    from rasterio.transform import from_origin

    h, w = np.asarray(bands[0]).shape
    with rasterio.open(path, "w", driver="GTiff", width=w, height=h, count=len(bands), dtype=dtype, crs="EPSG:32646",
                       transform=from_origin(600000, 2850000, 30, 30), nodata=nodata) as d:
        for i, b in enumerate(bands, start=1):
            d.write(np.asarray(b).astype(dtype), i)
    return path


def _grid(v):
    return np.full((20, 20), v, dtype=np.float64)


@pytest.mark.parametrize("index,true", [("ndvi", NDVI), ("evi", EVI)])
def test_index_from_landsat_digital_numbers(tmp_path, index, true):
    from terrax.processing.indices import compute_index_grid
    from terrax.processing.rio import Raster

    p = _tif(tmp_path / "landsat.tif", [_grid(landsat_dn(v)) for v in (BLUE, RED, NIR)])
    g, notes = compute_index_grid(Raster(p), index, {"blue": 0, "red": 1, "nir": 2})
    assert float(np.nanmean(g.data)) == pytest.approx(true, abs=1e-3)
    assert any("Landsat Collection 2 Level-2" in n for n in notes)


def test_reflectance_times_10000_is_not_taken_for_landsat(tmp_path):
    """Sentinel-2 L2A ×10,000 (as from Earth Engine): dark surfaces sit far below 5,000, so only the 10,000 scale applies."""
    from terrax.processing.indices import compute_index_grid
    from terrax.processing.rio import Raster

    bands = [_grid(v * 10000) for v in (BLUE, RED, NIR)]
    for b in bands:
        b[:2] = 300  # a strip of dark water
    p = _tif(tmp_path / "s2.tif", bands)
    for index, true in (("ndvi", NDVI), ("evi", EVI)):
        g, notes = compute_index_grid(Raster(p), index, {"blue": 0, "red": 1, "nir": 2})
        assert float(g.data[10, 10]) == pytest.approx(true, abs=1e-3)
        assert not any("Landsat" in n for n in notes)


def test_landsat_fill_value_does_not_hide_the_digital_numbers(tmp_path):
    """Collection 2 fill is DN 0; a file saved without its no-data tag still counts as Landsat."""
    from terrax.processing.indices import compute_index_grid
    from terrax.processing.rio import Raster

    bands = [_grid(landsat_dn(v)) for v in (RED, NIR)]
    for b in bands:
        b[:5] = 0
    p = _tif(tmp_path / "landsat_fill.tif", bands, nodata=None)
    g, _ = compute_index_grid(Raster(p), "ndvi", {"red": 0, "nir": 1})
    assert float(g.data[10, 10]) == pytest.approx(NDVI, abs=1e-3)


def test_water_from_landsat_digital_numbers(client, tmp_path):
    """A 10-column river: MNDWI over water (0.06, 0.01) = 0.71 and over land (0.08, 0.2) = −0.43 in reflectance, but
    on raw DN both are near 0 (water 0.05, land −0.04), and the river would be missed."""
    green, swir1 = _grid(0.08), _grid(0.2)
    green[:, 5:15], swir1[:, 5:15] = 0.06, 0.01
    p = _tif(tmp_path / "landsat_water.tif", [landsat_dn(green), _grid(landsat_dn(0.3)), landsat_dn(swir1)])
    with p.open("rb") as fh:
        fid = client.post("/api/files", files={"file": (p.name, fh, "image/tiff")}).json()["id"]
    r = run(client, "water", {"a": fid}, {"mode": "optical", "bands": {"green": 0, "nir": 1, "swir1": 2}})["result"]
    water = next(c for c in r["summary"]["classes"] if c["label"] == "Water")
    assert water["pixels"] == 200 and any("Landsat Collection 2 Level-2" in n for n in r["notes"])


def test_land_cover_ndvi_from_landsat_digital_numbers(tmp_path):
    from terrax.processing.landcover import classify_land_cover
    from terrax.processing.rio import Raster

    red, nir = _grid(RED), _grid(NIR)
    red[:, :10], nir[:, :10] = 0.04, 0.02  # water: NDVI = −0.333
    p = _tif(tmp_path / "landsat_lc.tif", [landsat_dn(red), landsat_dn(nir)])
    res = classify_land_cover(Raster(p), [0, 1], 2, {"red": 0, "nir": 1})
    assert sorted(round(c["ndvi"], 3) for c in res["stats"]) == [round(-0.02 / 0.06, 3), round(NDVI, 3)]
    assert any("Landsat Collection 2 Level-2" in n for n in res["notes"])
