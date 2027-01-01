"""Water & floods (tools/water/): edges written as 0 without a declared no-data value, and large images on different grids."""

from __future__ import annotations

import io

import numpy as np
import pytest
import rasterio

from terrax.processing.radar import analyze_radar, detect_scale, median_db
from terrax.processing.rio import Raster
from tests.test_water import E0, N0, _tif, run

LAKE = (slice(40, 80), slice(50, 90))  # 1,600 cells of 30 m
BANDS = {"green": 0, "nir": 1, "swir1": 2}
#: Surface reflectance → the numbers a product stores.
PRODUCTS = {
    "landsat-c2": lambda r: (r + 0.2) / 0.0000275,
    "s2-since-2022": lambda r: r * 10_000 + 1000,
    "s2-before-2022": lambda r: r * 10_000,
}


def _classes(client, res):
    tif = next(x for x in res["downloads"] if x["filename"].endswith("_water.tif"))
    with rasterio.open(io.BytesIO(client.get(tif["url"]).content)) as ds:
        return ds.read(1)


def _optical(stored, edge, seed=5):
    """Green, NIR and SWIR1 of land with a lake, as a product stores them, 0 in `edge`."""
    noise = np.random.default_rng(seed).normal(0, 0.004, (3, 100, 100))
    refl = np.stack([np.full((100, 100), v) for v in (0.09, 0.30, 0.22)])
    for band, wet in zip(refl, (0.06, 0.02, 0.01), strict=True):
        band[LAKE] = wet
    out = np.clip(np.round(stored(refl + noise)), 1, 65535)
    out[:, edge] = 0
    return list(out)


@pytest.mark.parametrize("bands", [BANDS, {"green": 0, "nir": 1}], ids=["mndwi", "ndwi"])
@pytest.mark.parametrize("product", PRODUCTS)
def test_zero_filled_edge_is_not_water(client, tmp_path, product, bands):
    """With an offset (Landsat Collection 2, Sentinel-2 since 2022) the fill 0 becomes the same negative reflectance in
    every band, whose index is 0 or has the wrong sign: the edge was mapped as water and pulled the threshold down."""
    edge = np.zeros((100, 100), dtype=bool)
    edge[:, :30] = True
    data = _optical(PRODUCTS[product], edge)
    params = {"mode": "optical", "bands": bands, "quality": False}
    if product == "s2-since-2022":  # too small an image to judge that 1000 was added: TerraX would ask
        params["s2Offset"] = "added"
    ref = run(client, "water", {"a": _tif(tmp_path, client, "declared.tif", data, 30, nodata=0)}, params)
    got = run(client, "water", {"a": _tif(tmp_path, client, "zero.tif", data, 30, nodata=None)}, params)
    cls = _classes(client, got)
    assert (cls[edge] == 0).all() and (cls[LAKE] == 2).all() and int((cls == 2).sum()) == 1600
    assert np.array_equal(cls, _classes(client, ref))
    assert got["result"]["threshold"] == pytest.approx(ref["result"]["threshold"])
    assert got["result"]["summary"]["observedPixels"] == 7000
    assert any("3,000 pixels have every band the water index uses at exactly 0" in n for n in got["result"]["notes"])
    assert not any("exactly 0" in n for n in ref["result"]["notes"])


def test_zero_in_one_band_is_still_a_measurement(client, tmp_path):
    data = _optical(PRODUCTS["s2-before-2022"], np.zeros((100, 100), dtype=bool))
    data[2][LAKE] = 0  # clear water can store 0 in SWIR1 while green does not
    res = run(client, "water", {"a": _tif(tmp_path, client, "dark.tif", data, 30, nodata=None)}, {"mode": "optical", "bands": BANDS, "quality": False})
    assert (_classes(client, res)[LAKE] == 2).all() and res["result"]["summary"]["observedPixels"] == 10_000


def _radar(share, seed=3):
    """VV and VH in dB: land, the lake at −21 dB, and the left `share` of the image written as 0."""
    rng = np.random.default_rng(seed)
    vv = rng.normal(-9, 1.2, (100, 100))
    lake = (slice(30, 70), slice(75, 95))  # 800 cells
    vv[lake] = rng.normal(-21, 1.2, (40, 20))
    vh = vv - 6
    n = round(100 * share)
    vv[:, :n], vh[:, :n] = 0, 0
    return [vv, vh], lake


@pytest.mark.parametrize("share", [0.45, 0.5, 0.55, 0.7])
def test_radar_db_is_recognised_behind_a_large_zero_filled_edge(client, tmp_path, share):
    """With more than half the image 0, the median that tells dB (negative) from power was 0, so the dB values were read
    as power, where a value below 0 means nothing: no pixel was left."""
    bands, lake = _radar(share)
    res = run(client, "water", {"a": _tif(tmp_path, client, "s1.tif", bands, 10, nodata=None)}, {"mode": "radar"})
    cls = _classes(client, res)
    assert res["result"]["summary"]["observedPixels"] == round(10_000 * (1 - share))
    assert (cls[:, : round(100 * share)] == 0).all() and (cls[lake] == 2).mean() > 0.9


def _file(path, bands, nodata=None):
    from rasterio.transform import from_origin

    with rasterio.open(path, "w", driver="GTiff", width=100, height=100, count=len(bands), dtype="float32", crs="EPSG:32646", transform=from_origin(E0, N0, 10, 10), nodata=nodata) as d:
        for i, b in enumerate(bands, 1):
            d.write(b.astype("float32"), i)
    return Raster(path, path.name)


def test_radar_scale_and_median_ignore_zeros(tmp_path):
    bands, _ = _radar(0.7)
    r = _file(tmp_path / "db.tif", bands)
    assert detect_scale(r, 0) == "db" and median_db(r, 0, "auto") == pytest.approx(-9.5, abs=1)
    power = [np.where(b == 0, 0, 10 ** (b / 10)) for b in bands]
    p = _file(tmp_path / "power.tif", power)
    assert detect_scale(p, 0) == "linear" and median_db(p, 0, "auto") == pytest.approx(median_db(r, 0, "auto"), abs=0.01)
    empty = _file(tmp_path / "empty.tif", [np.zeros((100, 100))] * 2)
    assert detect_scale(empty, 0) == "linear" and median_db(empty, 0, "auto") is None


def test_radar_tool_reads_db_behind_a_large_zero_filled_edge(tmp_path):
    bands, _ = _radar(0.7)
    d = analyze_radar([_file(tmp_path / "s1.tif", bands)], 0, 1)["dates"][0]
    assert d["vv"]["n"] == 3000 and -12 < d["vv"]["median"] < -8


def _lake_index(tmp_path, client, name, shape=(100, 100), shift=0, nodata=np.nan, lake=True):
    """A ready-made water index with the lake at the same place on the ground, on a grid `shift` cells further east and south."""
    v = np.random.default_rng(1).normal(-0.4, 0.03, (shape[0] + shift, shape[1] + shift))
    if lake:
        v[LAKE] = 0.5
    return _tif(tmp_path, client, name, [v[shift:, shift:]], 30, nodata=nodata, origin=(E0 + 30 * shift, N0 - 30 * shift))


def test_two_large_images_on_different_grids(client, tmp_path, monkeypatch):
    """Above TERRAX_GRID_PIXELS the first image is thinned for the analysis; the lined-up one has to be thinned alike.
    It was opened at full size, and the run stopped with an IndexError."""
    monkeypatch.setenv("TERRAX_GRID_PIXELS", "2500")  # 100 × 100 is read as 50 × 50
    ids = {"a": _lake_index(tmp_path, client, "before.tif"), "b": _lake_index(tmp_path, client, "after.tif", shape=(120, 110))}
    res = run(client, "water", ids, {"mode": "optical"})
    cls = _classes(client, res)
    assert cls.shape == (50, 50) and int((cls == 2).sum()) == 400 and int((cls == 3).sum()) == int((cls == 4).sum()) == 0


def test_a_series_of_large_images_on_different_grids(client, tmp_path, monkeypatch):
    monkeypatch.setenv("TERRAX_GRID_PIXELS", "2500")
    ids = [_lake_index(tmp_path, client, f"lake_2024-0{m}-01.tif", shape=s) for m, s in ((1, (100, 100)), (2, (120, 110)), (3, (100, 100)))]
    r = run(client, "water", {"images": ids}, {"mode": "optical"})["result"]
    assert [d["waterSharePct"] for d in r["dates"]] == pytest.approx([16, 16, 16], abs=0.1)


@pytest.mark.parametrize("nodata", [np.nan, None], ids=["declared", "not declared"])
def test_outside_the_later_image_is_unobserved(client, tmp_path, nodata):
    """The later image starts 20 cells further in, so its first 20 rows and columns are unknown, not index 0 (= water)."""
    ids = {"a": _lake_index(tmp_path, client, "before.tif", nodata=nodata, lake=False), "b": _lake_index(tmp_path, client, "after.tif", shift=20, nodata=nodata, lake=False)}
    res = run(client, "water", ids, {"mode": "optical", "threshold": 0})
    cls = _classes(client, res)
    assert (cls[:20] == 0).all() and (cls[:, :20] == 0).all() and (cls[20:, 20:] == 1).all()
