"""Empty cells written as a standard fill value that the file does not declare: in images, in the height model, and the limits of the files written."""

from __future__ import annotations

import numpy as np
import pytest

from tests.test_s2_offset import ROLES, _stand
from tests.test_water import _tif, run
from tests.test_water_edges import BANDS, LAKE, _classes, _optical

EDGE = np.zeros((100, 100), dtype=bool)
EDGE[:, :30] = True


@pytest.mark.parametrize("fill", [-9999, -32768])
@pytest.mark.parametrize("times", [1, 10_000], ids=["reflectance", "reflectance-x-10000"])
def test_an_empty_edge_of_an_image_is_not_water(client, tmp_path, times, fill):
    """The same negative value in both bands of an index gives 0 or the wrong sign, which the index reads as water."""
    data = [np.where(EDGE, fill, b / 10_000 * times) for b in _optical(lambda r: r * 10_000, np.zeros_like(EDGE))]
    res = run(client, "water", {"a": _tif(tmp_path, client, "edge.tif", data, 30, nodata=None)}, {"mode": "optical", "bands": BANDS, "quality": False})
    cls = _classes(client, res)
    assert int((cls[EDGE] == 2).sum()) == 0 and (cls[EDGE] == 0).all() and (cls[LAKE] == 2).all()
    assert any("3,000 pixels" in n and f"exactly {fill}" in n for n in res["result"]["notes"])


@pytest.mark.parametrize("fill", [0, -9999])
@pytest.mark.parametrize("mode", ["ndvi", "burn"])
def test_an_empty_edge_of_the_later_image_is_not_forest_loss(client, tmp_path, mode, fill):
    b = [_stand(6, shape=(100, 100))[k] / 10_000 for k in ("green", "red", "nir", "swir1", "swir2")]
    ids = {"a": _tif(tmp_path, client, "a.tif", b, 30, nodata=None), "b": _tif(tmp_path, client, "b.tif", [np.where(EDGE, fill, x) for x in b], 30, nodata=None)}
    r = run(client, "forest", ids, {"mode": mode, "bandsA": ROLES, "bandsB": ROLES, "forestThreshold": 0.5, "lossThreshold": -0.2})["result"]
    assert r["patches"]["count"] == 0 and r["validPixels"] == 7000


def test_fill_of_the_height_model_does_not_remove_flood_water(client, tmp_path):
    """A coastal plain under 3 m whose sea is −9999: water ran into channels 10 km deep, and the plain beside them counted as
    hillside. The Terrain and Canopy tools already leave such cells out."""
    n = 200
    col = np.tile(np.arange(n), (n, 1))
    z = np.maximum(0, (col - 60) * 0.02) + np.random.default_rng(8).normal(0, 0.05, (n, n)) + 0.5
    z[:, :60] = -9999
    wet = (col >= 60) & (col < 140)
    index = np.where(wet, 0.5, -0.5) + np.random.default_rng(9).normal(0, 0.02, (n, n))
    img = _tif(tmp_path, client, "index_20240101.tif", [index], 20)
    got = []
    for name, nodata in (("declared.tif", -9999), ("undeclared.tif", None)):
        r = run(client, "water", {"a": img, "dem": _tif(tmp_path, client, name, [z], 20, nodata=nodata)}, {"mode": "optical"})["result"]
        got.append(r["summary"]["classes"][1]["pixels"])
    assert got[0] == int(wet.sum()) and got[1] == got[0]
    assert any("undeclared.tif" in x and "-9999" in x for x in r["notes"])


def test_the_report_says_when_the_geojson_holds_fewer_bodies(client, tmp_path):
    a = np.full((300, 300), -0.5)
    a[1::4, 1::4] = 0.5  # 75 × 75 = 5,625 ponds of one cell
    r = run(client, "water", {"a": _tif(tmp_path, client, "ponds.tif", [a], 20)}, {"mode": "optical"})
    assert next(d for d in r["downloads"] if d["filename"].endswith(".geojson"))["features"] == 5000
    assert any("GeoJSON" in n and "5,000" in n and "5,625" in n for n in r["result"]["notes"])


def test_an_index_layer_leaves_out_and_names_an_undeclared_fill(tmp_path):
    """−9999 in red and in NIR gives NDVI 0, which looks like bare ground."""
    import rasterio
    from rasterio.transform import from_origin

    from terrax.processing.rio import Raster
    from terrax.tools.raster.rasterset import dataset

    b = [np.where(EDGE, -9999, _stand(7, shape=(100, 100))[k] / 10_000).astype("float32") for k in ("red", "nir")]
    with rasterio.open(tmp_path / "x.tif", "w", driver="GTiff", width=100, height=100, count=2, dtype="float32", crs="EPSG:32646", transform=from_origin(500000, 2800000, 10, 10)) as d:
        d.write(np.stack(b))
    for view in ({"mode": "index", "index": "ndvi", "bands": {"red": 0, "nir": 1}}, {"mode": "band", "band": 1}):
        ds, _ = dataset(Raster(tmp_path / "x.tif", "x.tif"), view)
        assert ds["validPixels"] == 7000 and any("3,000 pixels (30.0 %)" in h and "at exactly -9999, values written where there is no data," in h for h in ds["hints"]), view
