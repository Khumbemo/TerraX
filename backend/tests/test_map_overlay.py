"""Result overlays on the web map: reprojected tiles for every georeferenced grid, and a forest map of change only."""

import io
import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from terrax.tools.forest.forest import CHANGE_CLASSES

SAMPLES = Path(__file__).resolve().parent.parent / "data" / "samples"
COLOR = {c["label"]: tuple(c["color"]) for c in CHANGE_CLASSES}


def _lonlat_to_tile(lon, lat, z):
    n = 2**z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return int(x), int(y)


def _run(client, tool, inputs, params):
    ids = {k: client.post("/api/samples", json={"name": v}).json()["id"] for k, v in inputs.items()}
    job = client.post("/api/jobs", json={"tool": tool, "inputs": ids, "params": params}).json()
    assert job["state"] == "done", job.get("message")
    return job["result"]


def _pixels(client, url: str) -> np.ndarray:
    r = client.get(url)
    assert r.status_code == 200, r.status_code
    return np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA")).reshape(-1, 4)


@pytest.mark.parametrize(
    "tool,inputs,params",
    [
        ("forest", {"a": "forest_ndvi_2016_synthetic.tif", "b": "forest_ndvi_2024_synthetic.tif"}, {"mode": "ndvi"}),
        ("landcover", {"file": "satellite_4band_synthetic.tif"}, {"bands": [0, 1, 2, 3], "k": 4, "roles": {"red": 2, "nir": 3}}),
        ("raster", {"file": "satellite_4band_synthetic.tif"}, {"view": {"mode": "index", "index": "ndvi", "bands": {"red": 2, "nir": 3}}}),
        ("terrain", {"dem": "terrain_dem_synthetic.tif"}, {}),
    ],
)
def test_small_georeferenced_results_get_reprojected_tiles_by_default(client, tool, inputs, params):
    # The samples are a few hundred cells a side: before, only grids over 4,096 cells had tiles, and the map stretched
    # the picture over the latitude–longitude box instead, about 50 m off for the UTM forest sample.
    t = _run(client, tool, inputs, params)["map"]["image"]["tiles"]
    assert t and "{z}/{x}/{y}.png" in t["url"]


def test_forest_map_paints_only_change_and_outlines_the_loss_patches(client):
    res = _run(client, "forest", {"a": "forest_ndvi_2016_synthetic.tif", "b": "forest_ndvi_2024_synthetic.tif"}, {"mode": "ndvi"})
    img = res["map"]["image"]
    assert [x["label"] for x in img["legend"]] == ["Stable forest", "Forest loss", "Non-forest", "Vegetation gain"]
    assert [x["label"] for x in img["mapLegend"]] == ["Forest loss", "Vegetation gain"]

    # The map's tiles: only loss and gain are painted; stable forest and non-forest are clear.
    t = img["tiles"]
    w, s, e, n = t["bounds"]
    z = t["maxzoom"]
    (x0, y0), (x1, y1) = _lonlat_to_tile(w, n, z), _lonlat_to_tile(e, s, z)
    seen = set()
    clear = 0
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            r = client.get(t["url"].format(z=z, x=x, y=y))
            if r.status_code == 204:
                continue
            px = _pixels(client, t["url"].format(z=z, x=x, y=y))
            clear += int((px[:, 3] == 0).sum())
            seen |= {tuple(int(v) for v in p[:3]) for p in px[px[:, 3] > 0]}
    assert seen == {COLOR["Forest loss"], COLOR["Vegetation gain"]}
    assert clear > 0

    # The picture (result panel and report) keeps every class.
    pic = _pixels(client, img["url"])
    colors = {tuple(int(v) for v in p[:3]) for p in pic[pic[:, 3] > 0]}
    assert {COLOR["Stable forest"], COLOR["Non-forest"]} <= colors

    # The outline is the loss-patch GeoJSON: one feature per patch, as many as the result counts.
    fc = client.get(img["outline"]).json()
    assert fc["type"] == "FeatureCollection"
    assert len(fc["features"]) == res["result"]["patches"]["count"] == 5


def _tile_colors(client, t) -> set:
    w, s, e, n = t["bounds"]
    z = t["maxzoom"]
    (x0, y0), (x1, y1) = _lonlat_to_tile(w, n, z), _lonlat_to_tile(e, s, z)
    seen = set()
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            if client.get(t["url"].format(z=z, x=x, y=y)).status_code == 204:
                continue
            px = _pixels(client, t["url"].format(z=z, x=x, y=y))
            seen |= {tuple(int(v) for v in p[:3]) for p in px[px[:, 3] > 0]}
    return seen


LAKES = "lakes_6band_synthetic.tif"
BANDS = {"green": 1, "red": 2, "nir": 3, "swir1": 4, "rededge": 5}
RESERVOIR = [f"reservoir_mndwi_{d}_synthetic.tif" for d in ("2023-01-15", "2023-03-12", "2023-05-14", "2023-07-16", "2023-09-10", "2023-11-12")]


def _later_lakes(tmp_path) -> bytes:
    """The lakes sample with its western half made dry (NIR up, green and SWIR down): a later date with water gone."""
    import rasterio

    with rasterio.open(SAMPLES / LAKES) as src:
        prof, bands = src.profile, src.read()
    half = bands.shape[2] // 2
    bands[BANDS["green"], :, :half] = 0.05
    bands[BANDS["nir"], :, :half] = 0.35
    bands[BANDS["swir1"], :, :half] = 0.2
    out = tmp_path / "lakes_later.tif"
    with rasterio.open(out, "w", **prof) as dst:
        dst.write(bands)
    return out.read_bytes()


@pytest.mark.parametrize("two", [False, True])
def test_water_maps_leave_dry_land_clear(client, tmp_path, two):
    ids = {"a": client.post("/api/samples", json={"name": LAKES}).json()["id"]}
    if two:
        ids["b"] = client.post("/api/files", files={"file": ("lakes_later.tif", _later_lakes(tmp_path), "image/tiff")}).json()["id"]
    job = client.post("/api/jobs", json={"tool": "water", "inputs": ids, "params": {"bands": BANDS}}).json()
    assert job["state"] == "done", job.get("message")
    img = job["result"]["map"]["image"]
    dry = "Dry both dates" if two else "Land"
    legend = {x["label"]: tuple(int(v) for v in x["color"][4:-1].split(",")) for x in img["legend"]}
    assert dry in legend and dry not in [x["label"] for x in img["mapLegend"]]
    seen = _tile_colors(client, img["tiles"])
    assert seen and legend[dry] not in seen
    pic = _pixels(client, img["url"])
    assert legend[dry] in {tuple(int(v) for v in p[:3]) for p in pic[pic[:, 3] > 0]}  # the picture keeps it


def test_water_occurrence_map_leaves_never_water_clear(client):
    ids = [client.post("/api/samples", json={"name": n}).json()["id"] for n in RESERVOIR]
    job = client.post("/api/jobs", json={"tool": "water", "inputs": {"images": ids}, "params": {}}).json()
    assert job["state"] == "done", job.get("message")
    img = job["result"]["map"]["image"]
    legend = {x["label"]: tuple(int(v) for v in x["color"][4:-1].split(",")) for x in img["legend"]}
    assert [x["label"].split(" (")[0] for x in img["mapLegend"]] == ["Water at times", "Water almost always"]
    seen = _tile_colors(client, img["tiles"])
    assert seen and legend["Never water"] not in seen


def test_tiles_carry_the_result_cell_size(client):
    res = _run(client, "forest", {"a": "forest_ndvi_2016_synthetic.tif", "b": "forest_ndvi_2024_synthetic.tif"}, {"mode": "ndvi"})
    assert res["map"]["image"]["tiles"]["cellM"] == [30.0, 30.0]  # the sample's UTM grid has 30 m cells


def test_cell_size_in_metres_for_projected_and_geographic_grids():
    from rasterio.transform import from_origin

    from terrax.processing.maptiles import cell_size_m

    assert cell_size_m(from_origin(603000, 2846000, 30, 30), "EPSG:32646", 240, 200) == (30.0, 30.0)
    # New York State Plane (US survey feet): 10 ft = 3.048006 m.
    assert cell_size_m(from_origin(0, 0, 10, 10), "EPSG:2263", 10, 10) == pytest.approx((3.048006, 3.048006), rel=1e-6)
    # 0.00025° cells centred near 25.65° N, measured on WGS84 with pyproj's Geod (independent of the code's call order).
    from pyproj import Geod

    g = Geod(ellps="WGS84")
    lon, lat = 94.0 + 200 * 0.00025, 25.7 - 200 * 0.00025
    want = (g.inv(lon, lat, lon + 0.00025, lat)[2], g.inv(lon, lat, lon, lat + 0.00025)[2])
    got = cell_size_m(from_origin(94.0, 25.7, 0.00025, 0.00025), "EPSG:4326", 400, 400)
    assert got == pytest.approx(want, rel=1e-9) and 25.0 < got[0] < 25.2 and 27.6 < got[1] < 27.8
