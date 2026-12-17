"""Result overlays on the web map: reprojected tiles for every georeferenced grid, and a forest map of change only."""

import io
import math

import numpy as np
import pytest
from PIL import Image

from terrax.processing.forest import CHANGE_CLASSES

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
