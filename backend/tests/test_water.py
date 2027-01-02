"""Surface water and floods (tools/water/): thresholds, optical and radar, one date and two."""

import re

import numpy as np
import pytest

from tests.areas import REL, ground_at
from tests.test_tools import run, run_err

E0, N0 = 600000, 2850000


def G(grid_ha: float) -> float:
    """Ground hectares of `grid_ha` hectares of this file's UTM grid (tests/areas.py)."""
    return ground_at(grid_ha, 32646, E0, N0)


def crofton_block(rows: int, cols: int, d: float) -> float:
    """Cauchy–Crofton perimeter (four directions) of an axis-aligned block of rows × cols square cells of side d, by hand:
    2·rows row crossings, 2·cols column crossings and 2·(rows + cols − 1) on each diagonal, so
    P = π/8 · [2(rows + cols)·d + 4(rows + cols − 1)·d/√2] (the true perimeter is 2(rows + cols)·d; this is about 5 % less)."""
    return np.pi / 8 * (2 * (rows + cols) * d + 4 * (rows + cols - 1) * d / np.sqrt(2))


def _tif(tmp_path, client, name, bands, res, nodata=np.nan, origin=(E0, N0)):
    import rasterio
    from rasterio.transform import from_origin

    p = tmp_path / name
    h, w = bands[0].shape
    with rasterio.open(p, "w", driver="GTiff", width=w, height=h, count=len(bands), dtype="float32", crs="EPSG:32646", transform=from_origin(*origin, res, res), nodata=nodata) as d:
        for i, b in enumerate(bands, start=1):
            d.write(b.astype(np.float32), i)
    with p.open("rb") as fh:
        return client.post("/api/files", files={"file": (name, fh, "image/tiff")}).json()["id"]


def test_otsu_only_when_the_histogram_splits():
    from terrax.tools.water.water import INDEX_DEFAULT, INDEX_RANGE, auto_threshold

    rng = np.random.default_rng(0)
    split = np.concatenate([rng.normal(0.5, 0.05, 3000), rng.normal(-0.4, 0.05, 7000)])
    thr, note = auto_threshold(split, INDEX_RANGE, INDEX_DEFAULT, "")
    assert -0.3 < thr < 0.3 and "Otsu" in note and "clearly apart" in note
    # All land: Otsu still splits the one peak, but it is not bimodal, so the standard 0 is used. The Gaussian mixture
    # must decide this: the two halves of one bell curve, cut at Otsu's threshold, are D ≈ 2.6 apart.
    from terrax.tools.water.water import ashman_d

    land = rng.normal(-0.4, 0.05, 10000)
    assert ashman_d(land) < 2 and ashman_d(split) > 5
    land = land * 0.5  # centred at −0.2, inside the plausible range: only the bimodality test can reject it
    thr, note = auto_threshold(land, INDEX_RANGE, INDEX_DEFAULT, "")
    assert thr == 0 and "not clearly bimodal" in note


def test_optical_flood_from_two_dates_with_a_cloud_mask(client, tmp_path, monkeypatch):
    """Landsat-like 7-band files at 30 m (QA_PIXEL in band 7). A river in columns 40–49 widens to 30–59; rows 0–9 are
    cloudy on the second date. MNDWI over water ≈ 0.71, over land ≈ −0.43."""
    def scene(water_cols, cloud_rows=None):
        land = {"green": 0.08, "nir": 0.3, "swir1": 0.2}
        wet = {"green": 0.06, "nir": 0.02, "swir1": 0.01}
        b = {k: np.full((100, 100), v) for k, v in land.items()}
        for k in b:
            b[k][:, water_cols] = wet[k]
        qa = np.full((100, 100), 64.0)
        if cloud_rows is not None:
            qa[cloud_rows] = 8.0  # bit 3: cloud
            for k in b:
                b[k][cloud_rows] = 0.5
        return [np.full((100, 100), 0.03), b["green"], np.full((100, 100), 0.04), b["nir"], b["swir1"], np.full((100, 100), 0.1), qa]

    a = _tif(tmp_path, client, "before.tif", scene(slice(40, 50)), 30)
    b = _tif(tmp_path, client, "after.tif", scene(slice(30, 60), slice(0, 10)), 30)
    params = {"mode": "optical", "bands": {"green": 1, "nir": 3, "swir1": 4}, "qa": {"band": 6, "kind": "landsat"}}
    res = run(client, "water", {"a": a, "b": b}, params)
    r = res["result"]
    # Noise-free water (0.71) and land (−0.43) leave an empty gap: Otsu takes its middle, not an edge next to a peak.
    assert r["index"] == "MNDWI" and r["threshold"] == pytest.approx(0.14, abs=0.01) and any("by Otsu's method" in n for n in r["notes"])
    by = {c["label"]: c for c in r["summary"]["classes"]}
    # 90 clear rows × 10 river columns × 0.09 ha, and 90 × 20 newly flooded columns.
    assert by["Water both dates"]["ha"] == pytest.approx(G(81), rel=REL) and by["New water (flood)"]["ha"] == pytest.approx(G(162), rel=REL)
    assert by["Water gone"]["pixels"] == 0 and r["summary"]["observedPixels"] == 9000
    assert any("removed 10.0 % of pixels" in n for n in r["notes"])
    poly = next(d for d in res["downloads"] if d["filename"].endswith("_new_water.geojson"))
    assert poly["features"] == 2  # the two banks of the flood
    # Water bodies on the later date: the widened river (columns 30–59) below the cloud, 90 × 30 × 0.09 ha, of which
    # 90 × 20 cells are new; it touches the cloud and the image edge, so its full extent is unknown.
    river = res["result"]["bodies"]
    assert river["count"] == 1 and river["truncated"] == 1
    assert river["top"][0]["area_ha"] == pytest.approx(G(243), rel=REL) and river["top"][0]["new_water_ha"] == pytest.approx(G(162), rel=REL)
    assert "New water (flood)" in res["markdown"] and "Xu 2006" in res["markdown"]
    # Read on a coarser grid (2 × 2 original pixels a cell), the report says so; the river's edges fall on cell edges, so
    # the areas are unchanged.
    monkeypatch.setenv("TERRAX_GRID_PIXELS", "2500")
    coarse = run(client, "water", {"a": a, "b": b}, params)["result"]
    monkeypatch.delenv("TERRAX_GRID_PIXELS")
    assert any("resampled grid (each cell = 4 original pixels" in n for n in coarse["notes"]) and not any("resampled" in n for n in r["notes"])
    assert {c["label"]: c["ha"] for c in coarse["summary"]["classes"]} == pytest.approx({c["label"]: c["ha"] for c in r["summary"]["classes"]})
    # One date: water only; NDWI when no SWIR band is named.
    one = run(client, "water", {"a": a}, {"mode": "optical", "bands": {"green": 1, "nir": 3}})["result"]
    assert one["index"] == "NDWI" and next(c for c in one["summary"]["classes"] if c["label"] == "Water")["ha"] == pytest.approx(G(90), rel=REL)


def test_radar_flood_excludes_permanently_dark_ground(client, tmp_path):
    """Sentinel-1-like VV at 10 m with speckle: land −10 dB, calm water −23 dB. A river in columns 40–49 floods to
    30–59 (20 ha new water); columns 80–89 are tarmac, dark on both dates, which must not count as flood."""
    rng = np.random.default_rng(4)

    def vv(water_cols):
        mean = np.full((100, 100), 0.1)
        mean[:, water_cols] = 0.005
        mean[:, 80:90] = 0.005
        return mean * rng.gamma(4.4, 1 / 4.4, mean.shape)  # speckle, ENL 4.4

    a = _tif(tmp_path, client, "s1_before.tif", [vv(slice(40, 50)), vv(slice(40, 50)) * 0.2], 10)
    after = [vv(slice(30, 60)), vv(slice(30, 60)) * 0.2]
    b = _tif(tmp_path, client, "s1_after.tif", after, 10)
    res = run(client, "water", {"a": a, "b": b}, {"mode": "radar"})
    r = res["result"]
    assert r["unit"] == "dB" and -24 <= r["threshold"] <= -12 and any("Otsu" in n for n in r["notes"])
    by = {c["label"]: c["ha"] for c in r["summary"]["classes"]}
    assert by["New water (flood)"] == pytest.approx(20, rel=0.05)
    assert by["Water both dates"] == pytest.approx(20, rel=0.05)  # the river and the tarmac: dark before and after
    assert "double bounce" in res["markdown"]
    # The later image on another grid (its corner 3 cells further east and 2 further north, one column and row more) is
    # put on the first one's grid by nearest neighbour: the same water, and a note.
    later = [np.pad(x, ((2, 0), (3, 0)), mode="edge") for x in after]  # the same ground, 2 more rows above and 3 more columns west
    moved = _tif(tmp_path, client, "s1_after_moved.tif", later, 10, origin=(E0 - 30, N0 + 20))
    r2 = run(client, "water", {"a": a, "b": moved}, {"mode": "radar"})["result"]
    assert {c["label"]: c["pixels"] for c in r2["summary"]["classes"]} == {c["label"]: c["pixels"] for c in r["summary"]["classes"]}
    assert any("resampled onto the grid of s1_before.tif" in n and "nearest neighbour" in n for n in r2["notes"])
    # An image that does not overlap cannot be lined up.
    far = _tif(tmp_path, client, "far.tif", [np.full((50, 50), 0.1)], 10, origin=(E0 + 100_000, N0))
    assert "could not be lined up" in run_err(client, "water", {"a": a, "b": far}, {"mode": "radar"})
    assert "optical" in run_err(client, "water", {"a": a}, {"mode": "lidar"})


def _valley(res, cols, rows):
    """A straight valley along easting E0 + 1500 m (column 50 at 30 m), sides rising 1 m every 6 m across, the floor
    falling 0.5 m every 30 m southwards: water drains straight across to the river, so HAND is exactly |dx| / 6."""
    x = E0 + (np.arange(cols) + 0.5) * res
    y = N0 - (np.arange(rows) + 0.5) * res
    return np.abs(x[None, :] - (E0 + 1515)) / 6 + (y[:, None] - (N0 - rows * res)) * 0.5 / 30


def test_hand_is_the_height_above_the_channel():
    from terrax.processing.rio import Ground
    from terrax.processing.terrain import height_above_drainage

    z = _valley(30, 101, 100)
    geo = Ground(np.full(100, 900.0), np.full(100, 30.0), np.full(100, 30.0), "")
    hand, flow = height_above_drainage(z, geo, 0.05e6)
    assert flow["acc"][99, 50] > 0.05e6
    np.testing.assert_allclose(hand[:, 47:54], np.tile([15, 10, 5, 0, 5, 10, 15], (100, 1)), atol=1e-6)
    np.testing.assert_allclose(hand[50, 80], 150, atol=1e-6)


def test_hand_removes_water_on_hillsides(client, tmp_path):
    """A river (columns 48–52, at most 10 m above the channel) and a dark, water-like patch on the hillside (columns
    70–75, 100–125 m up). With the DEM, only the patch is removed, also with a coarser DEM on its own grid. Channels
    start at 0.1 km²: a whole hillside drains less (0.045 km² at 30 m, 0.09 km² at 60 m), so only the river is a channel;
    a smaller threshold would turn the long planar hillsides into channels themselves (HAND 0)."""
    land = {"green": 0.08, "nir": 0.3, "swir1": 0.2}
    wet = {"green": 0.06, "nir": 0.02, "swir1": 0.01}
    b = {k: np.full((100, 100), v) for k, v in land.items()}
    for k in b:
        b[k][:, 48:53] = wet[k]
        b[k][10:20, 70:76] = wet[k]
    img = _tif(tmp_path, client, "valley.tif", [b["green"], b["nir"], b["swir1"]], 30)
    params = {"mode": "optical", "bands": {"green": 0, "nir": 1, "swir1": 2}, "threshold": 0}
    plain = run(client, "water", {"a": img}, params)["result"]
    assert plain["summary"]["classes"][1]["ha"] == pytest.approx(G(45 + 5.4), rel=REL) and plain["hand"] is None
    for res, size in ((30, 100), (60, 50)):
        dem = _tif(tmp_path, client, f"dem{res}.tif", [_valley(res, size, size)], res)
        r = run(client, "water", {"a": img, "dem": dem}, {**params, "streamKm2": 0.1})["result"]
        assert r["summary"]["classes"][1]["ha"] == pytest.approx(G(45), rel=REL), res
        assert r["hand"]["ha"] == pytest.approx(G(5.4), rel=REL) and r["hand"]["handMax"] == 15
        removed = [float(m.group(1)) for n in r["notes"] if (m := re.search(r"above its nearest channel was removed \(([\d.]+) ha\)", n))]
        assert removed == [pytest.approx(G(5.4), rel=1e-3)] and any("HAND" in n and "known for 100 %" in n for n in r["notes"])  # 4 significant figures
    # A higher limit keeps the patch.
    assert run(client, "water", {"a": img, "dem": dem}, {**params, "streamKm2": 0.1, "handMax": 200})["result"]["summary"]["classes"][1]["ha"] == pytest.approx(G(50.4), rel=REL)


def test_water_body_inventory_known_shapes():
    """Perimeter, area, centroid, size class and truncation of hand-made bodies on a 30 m UTM grid."""
    from rasterio.transform import from_origin
    from rasterio.warp import transform as warp

    from terrax.processing.rio import Ground
    from terrax.tools.water.waterbodies import inventory, rows, shore_development

    w = np.zeros((40, 40), dtype=bool)
    w[5:15, 5:15] = True  # 10 × 10 square: 9 ha, 1,200 m around
    w[20, 20] = True  # one pixel: 0.09 ha
    w[25, 25] = w[26, 26] = True  # diagonal neighbours: one body (8-connected)
    w[30:40, 0:3] = True  # against the image edge: truncated
    w[2, 30:33] = True  # next to unknown cells: truncated
    unknown = np.zeros_like(w)
    unknown[1, 31] = True
    geo = Ground(np.full(40, 900.0), np.full(40, 30.0), np.full(40, 30.0), "")
    t = from_origin(E0, N0, 30, 30)
    inv = inventory(w, unknown, geo, t, "EPSG:32646", False)
    assert inv.count == 5 and inv.removed == 0
    r = {x["id"]: x for x in rows(inv)}
    square = crofton_block(10, 10, 30)  # 1104.3 m against the true 1,200 m (−8 %: a straight shore along the grid, at its smallest)
    assert r[1]["area_ha"] == pytest.approx(9) and r[1]["perimeter_m"] == pytest.approx(square, abs=0.05) and not r[1]["truncated"]
    assert r[1]["shore_dev"] == pytest.approx(square / (2 * np.sqrt(np.pi * 90000)), abs=1e-3) and r[1]["size_class"] == "1–10 ha"
    lon, lat = warp("EPSG:32646", "EPSG:4326", [E0 + 300], [N0 - 300])  # the square's centre, 10 pixels from the corner
    assert r[1]["lon"] == pytest.approx(lon[0], abs=1e-6) and r[1]["lat"] == pytest.approx(lat[0], abs=1e-6)
    assert r[2]["area_ha"] == pytest.approx(2.7) and r[2]["truncated"]  # 10 × 3 at the edge
    by_area = sorted(r.values(), key=lambda x: x["area_ha"])
    one, pair, strip = by_area[0], by_area[1], by_area[2]
    # Too small for their shape to show: the circle of their area (the four-direction estimates, 80.4 and 144.2 m, are less).
    assert one["area_ha"] == pytest.approx(0.09) and one["perimeter_m"] == pytest.approx(2 * np.sqrt(np.pi * 900), abs=0.05) and not one["truncated"]
    assert one["shore_dev"] == pytest.approx(1)
    assert pair["area_ha"] == pytest.approx(0.18) and pair["perimeter_m"] == pytest.approx(2 * np.sqrt(np.pi * 1800), abs=0.05)
    assert strip["area_ha"] == pytest.approx(0.27) and strip["truncated"]
    assert shore_development(0.09, 120) == pytest.approx(4 / (2 * np.sqrt(np.pi)))
    # A minimum area drops the single pixel and the diagonal pair; ids stay largest first.
    small = inventory(w, unknown, geo, t, "EPSG:32646", False, min_ha=0.2)
    assert small.count == 3 and small.removed == 2 and small.removed_ha == pytest.approx(0.27)
    assert list(small.area_ha[1:]) == pytest.approx([9, 2.7, 0.27])


def _lakes():
    """Six bands (blue, green, red, NIR, SWIR1, red-edge 705 nm) at 30 m. Lake A (rows 10–29, cols 10–29) is clear:
    NDTI = (0.03 − 0.06) / 0.09 = −1/3, NDCI = (0.02 − 0.03) / 0.05 = −0.2. Lake B (rows 50–59, cols 60–79) is turbid
    and green: NDTI = 0.02 / 0.18 = 1/9, NDCI = 0.02 / 0.22 = 1/11; its shore ring is mixed (red 0.2), which interior-only
    statistics must ignore."""
    land = {"blue": 0.05, "green": 0.08, "red": 0.06, "nir": 0.3, "swir1": 0.2, "re": 0.15}
    b = {k: np.full((100, 100), v) for k, v in land.items()}
    for k, v in {"blue": 0.04, "green": 0.06, "red": 0.03, "nir": 0.02, "swir1": 0.01, "re": 0.02}.items():
        b[k][10:30, 10:30] = v
    for k, v in {"blue": 0.05, "green": 0.08, "red": 0.10, "nir": 0.04, "swir1": 0.01, "re": 0.12}.items():
        b[k][50:60, 60:80] = v
    ring = np.zeros((100, 100), dtype=bool)
    ring[50:60, 60:80] = True
    ring[51:59, 61:79] = False
    b["red"][ring] = 0.2
    return [b[k] for k in ("blue", "green", "red", "nir", "swir1", "re")]


def test_water_bodies_and_quality_from_one_image(client, tmp_path):
    img = _tif(tmp_path, client, "lakes.tif", _lakes(), 30)
    params = {"mode": "optical", "bands": {"green": 1, "red": 2, "nir": 3, "swir1": 4, "rededge": 5}}
    res = run(client, "water", {"a": img}, params)
    r = res["result"]
    bodies = r["bodies"]
    assert bodies["count"] == 2 and bodies["ha"] == pytest.approx(G(54), rel=REL) and bodies["truncated"] == 0
    a, b = bodies["top"]
    assert a["area_ha"] == pytest.approx(G(36), rel=REL) and a["perimeter_m"] == pytest.approx(crofton_block(20, 20, 30), abs=0.05)
    assert b["area_ha"] == pytest.approx(G(18), rel=REL) and b["perimeter_m"] == pytest.approx(crofton_block(10, 20, 30), abs=0.05)
    assert a["ndti"] == pytest.approx(-1 / 3, abs=1e-4) and a["ndci"] == pytest.approx(-0.2, abs=1e-4)
    assert b["ndti"] == pytest.approx(1 / 9, abs=1e-4) and b["ndci"] == pytest.approx(1 / 11, abs=1e-4)  # the mixed shore is left out
    assert {s["label"]: s["count"] for s in bodies["sizes"]} == {"under 1 ha": 0, "1–10 ha": 0, "10–100 ha": 2, "100 ha or more": 0}
    q = r["quality"]
    # 324 interior pixels of lake A, 144 of lake B.
    assert q["ndti"]["pixels"] == 468 and q["ndti"]["median"] == pytest.approx(-1 / 3, abs=1e-4) and q["ndti"]["p90"] == pytest.approx(1 / 9, abs=1e-4)
    assert q["ndci"]["pixels"] == 468 and q["ndtiImage"]["url"] and q["ndciImage"]["url"]
    md = res["markdown"]
    assert f"| {a['lat']:.5f} | {a['lon']:.5f} |" in md  # coordinates to about a metre, not 3 significant figures
    assert "### Water bodies" in md and "### Water quality indicators" in md and "Lacaux" in md and "Mishra & Mishra 2012" in md
    csv_dl = next(d for d in res["downloads"] if d["filename"] == "lakes_water_bodies.csv")
    text = client.get(csv_dl["url"]).text.splitlines()
    assert text[0] == "id,area_ha,perimeter_m,shore_dev,lon,lat,size_class,truncated,ndti,ndci" and len(text) == 3
    gj = client.get(next(d for d in res["downloads"] if d["filename"] == "lakes_water_bodies.geojson")["url"]).json()
    assert [f["properties"]["id"] for f in gj["features"]] == [1, 2] and gj["features"][0]["properties"]["area_ha"] == pytest.approx(G(36), rel=REL)
    # Without a red-edge band only NDTI; without red, no quality at all.
    no_re = run(client, "water", {"a": img}, {**params, "bands": {"green": 1, "red": 2, "swir1": 4}})["result"]
    assert no_re["quality"]["ndti"] and "ndci" not in no_re["quality"] and any("needs a red-edge band" in n for n in no_re["notes"])
    no_red = run(client, "water", {"a": img}, {**params, "bands": {"green": 1, "swir1": 4}})["result"]
    assert no_red["quality"] is None and any("not estimated" in n for n in no_red["notes"]) and no_red["bodies"]["count"] == 2
    # A minimum area larger than lake B leaves only lake A.
    big = run(client, "water", {"a": img}, {**params, "mmuHa": 20})["result"]["bodies"]
    assert big["count"] == 1 and big["removed"] == 1


def _index(tmp_path, client, name, wet_cols, cloud_rows=None):
    v = np.full((50, 50), -0.4)
    v[:, 0:10] = 0.6
    v[:, wet_cols] = 0.6
    if cloud_rows is not None:
        v[cloud_rows] = np.nan
    return _tif(tmp_path, client, name, [v], 30)


def test_water_over_time(client, tmp_path):
    """Five dated water-index images on a 50 × 50 grid at 30 m. Columns 0–9 are always water; columns 10–19 only on
    two dates; the 2024-05-01 image is cloudy over rows 0–24. Occurrence: 100 % in columns 0–9; in columns 10–19,
    2 of 4 valid observations (50 %) in the cloudy rows and 2 of 5 (40 %) below."""
    seasonal = slice(10, 20)
    none = slice(0, 0)
    ids = [_index(tmp_path, client, "lake_2024-01-15.tif", none), _index(tmp_path, client, "lake_2024-03-01.tif", none),
           _index(tmp_path, client, "lake_2024-05-01.tif", none, slice(0, 25)), _index(tmp_path, client, "lake_2024-07-15.tif", seasonal),
           _index(tmp_path, client, "lake_2024-09-01.tif", seasonal)]
    res = run(client, "water", {"images": ids[::-1]}, {"mode": "optical"})  # any order: sorted by date
    r = res["result"]
    assert r["series"] and -0.3 < r["threshold"] < 0.3 and r["minObs"] == 3
    by = {c["id"]: c["ha"] for c in r["classes"]}
    assert by[3] == pytest.approx(G(45), rel=REL) and by[2] == pytest.approx(G(45), rel=REL) and by[1] == pytest.approx(G(135), rel=REL)
    d = r["dates"]
    assert [x["date"] for x in d] == ["2024-01-15", "2024-03-01", "2024-05-01", "2024-07-15", "2024-09-01"]
    assert d[2]["observedPct"] == pytest.approx(50) and d[2]["waterHa"] == pytest.approx(G(22.5), rel=REL) and d[2]["waterSharePct"] == pytest.approx(20)
    assert d[3]["waterHa"] == pytest.approx(G(90), rel=REL) and d[0]["waterSharePct"] == pytest.approx(20)
    body = r["bodies"]["top"][0]
    assert r["bodies"]["count"] == 1 and body["area_ha"] == pytest.approx(G(90), rel=REL) and body["almost_always_ha"] == pytest.approx(G(45), rel=REL)
    assert body["mean_occurrence_pct"] == pytest.approx((100 * 500 + 50 * 250 + 40 * 250) / 1000, abs=0.05) and body["truncated"]
    import io

    import rasterio

    tif = next(x for x in res["downloads"] if x["filename"].endswith("_occurrence.tif"))
    with rasterio.open(io.BytesIO(client.get(tif["url"]).content)) as ds:
        occ = ds.read(1)
    assert occ[0, 0] == 100 and occ[0, 15] == pytest.approx(50) and occ[40, 15] == pytest.approx(40) and occ[40, 40] == 0
    csv_text = client.get(next(x for x in res["downloads"] if x["filename"].endswith("_water_by_date.csv"))["url"]).text
    assert csv_text.splitlines()[3].startswith(f"2024-05-01,lake_2024-05-01.tif,50.0,250,{round(G(22.5), 4)},20.0")
    assert sum("one band, read as a water index" in n for n in r["notes"]) == 1 and any(n.startswith("All 5 images have one band") for n in r["notes"])
    assert "| 2024-05-01 | lake_2024-05-01.tif | 50.0 % |" in res["markdown"]
    assert "Pekel et al. 2016" in res["markdown"] and "### Water on each date" in res["markdown"]
    # Requiring 5 valid observations leaves the cloudy rows out.
    strict = run(client, "water", {"images": ids}, {"mode": "optical", "minObs": 5})["result"]
    assert {c["id"]: c["ha"] for c in strict["classes"]}[1] == pytest.approx(G(135 / 2), rel=REL)
    # Refusals: too few images, an undated file, two images of one date, another grid.
    assert "between 3 and" in run_err(client, "water", {"images": ids[:2]}, {"mode": "optical"})
    undated = _index(tmp_path, client, "lake.tif", none)
    assert "No date found in: lake.tif" in run_err(client, "water", {"images": [*ids[:2], undated]}, {"mode": "optical"})
    twin = _index(tmp_path, client, "lake_20240115_b.tif", none)
    assert "same date" in run_err(client, "water", {"images": [*ids[:2], twin]}, {"mode": "optical"})
    far = _tif(tmp_path, client, "lake_2024-11-01.tif", [np.full((40, 40), 0.5)], 30, origin=(E0 + 100_000, N0))
    assert "could not be lined up" in run_err(client, "water", {"images": [*ids[:2], far]}, {"mode": "optical"})
    other = _tif(tmp_path, client, "lake_2024-12-01.tif", [np.full((30, 30), 0.5)], 30, origin=(E0 + 60, N0))  # overlapping, another grid
    aligned = run(client, "water", {"images": [*ids[:2], other]}, {"mode": "optical"})["result"]
    assert any("1 of the 3 images (lake_2024-12-01.tif) were on a different grid" in n for n in aligned["notes"])


def test_aligning_by_nearest_neighbour_keeps_mask_classes(tmp_path):
    """Half a cell off: bilinear resampling of a Sentinel-2 SCL band invents classes at the edges (vegetation 4 beside
    cloud 9 gives 6, "water"); nearest neighbour keeps only the codes the band had."""
    import rasterio
    from rasterio.transform import from_origin

    from terrax.processing.rio import warp_to_grid

    scl = np.full((40, 40), 4, dtype=np.uint8)
    scl[10:20, 10:20] = 9
    for name, origin in (("target.tif", (E0, N0)), ("scl.tif", (E0 - 5, N0 + 5))):
        with rasterio.open(tmp_path / name, "w", driver="GTiff", width=40, height=40, count=1, dtype="uint8", crs="EPSG:32646", transform=from_origin(*origin, 10, 10)) as d:
            d.write(scl, 1)
    for nearest, out in ((True, "near.tif"), (False, "bilin.tif")):
        assert warp_to_grid(tmp_path / "scl.tif", tmp_path / "target.tif", tmp_path / out, nearest=nearest)
    with rasterio.open(tmp_path / "near.tif") as d:
        assert set(np.unique(d.read(1))) <= {0, 4, 9}  # 0: outside the source
    with rasterio.open(tmp_path / "bilin.tif") as d:
        assert set(np.unique(d.read(1))) - {0, 4, 9}  # in-between codes


def test_crofton_perimeters_of_circles_rotated_squares_and_an_ellipse():
    """Pixel edges overstate a round shore by 4/π ≈ 27 % at any resolution; the Cauchy–Crofton estimate does not."""
    import math

    from terrax.tools.water.waterbodies import perimeters

    def per(mask, dx=1.0, dy=1.0):
        return perimeters(mask.astype(np.int32), 1, np.full(mask.shape[0], dx), np.full(mask.shape[0], dy))[1]

    yy, xx = np.mgrid[0:200, 0:200] + 0.5
    for r in (10, 20, 80):
        assert per(np.hypot(yy - 100.3, xx - 99.8) < r) == pytest.approx(2 * math.pi * r, rel=0.015)
    for deg in (0, 10, 22.5, 30, 45):  # a 60-pixel square: −5 % to +2 % depending on the angle
        a = math.radians(deg)
        u, v = (xx - 100) * math.cos(a) + (yy - 100) * math.sin(a), -(xx - 100) * math.sin(a) + (yy - 100) * math.cos(a)
        assert -0.06 < per((abs(u) < 30) & (abs(v) < 30)) / 240 - 1 < 0.025, deg
    h = (40 / 120) ** 2  # ellipse with semi-axes 80 and 40: Ramanujan's second approximation
    assert per(((xx - 100) / 80) ** 2 + ((yy - 100) / 40) ** 2 < 1) == pytest.approx(math.pi * 120 * (1 + 3 * h / (10 + math.sqrt(4 - 3 * h))), rel=0.01)
    gy, gx = np.mgrid[0:60, 0:120] + 0.5  # cells 0.5 wide and 1 high, as on a latitude–longitude grid
    assert per(np.hypot(gy - 30, gx * 0.5 - 30) < 20, dx=0.5) == pytest.approx(2 * math.pi * 20, rel=0.01)


def test_sentinel2_numbers_with_and_without_the_2022_offset_give_the_same_water_and_quality(client, tmp_path):
    """Reflectance, reflectance × 10,000, and × 10,000 + 1000 (L2A processing baseline 04.00, from January 2022) of one
    scene: the same water and the same NDTI, since the offset is found from the darkest values and removed."""
    n = 60
    green, red, nir, swir1 = (np.full((n, n), v) for v in (0.08, 0.06, 0.35, 0.20))  # vegetation
    lake = np.zeros((n, n), bool)
    lake[10:40, 10:40] = True  # 900 cells: water, with a 28 × 28 interior
    for band, v in ((green, 0.06), (red, 0.035), (nir, 0.03), (swir1, 0.012)):
        band[lake] = v
    want_ndti = (0.035 - 0.06) / (0.035 + 0.06)
    params = {"mode": "optical", "bands": {"green": 0, "red": 1, "nir": 2, "swir1": 3}}
    for name, f in (("refl.tif", lambda b: b), ("dn.tif", lambda b: np.round(b * 1e4)), ("dn_offset.tif", lambda b: np.round(b * 1e4) + 1000)):
        r = run(client, "water", {"a": _tif(tmp_path, client, name, [f(b) for b in (green, red, nir, swir1)], 10)}, params)["result"]
        water = next(c for c in r["summary"]["classes"] if c["label"] == "Water")
        assert water["pixels"] == 900, name
        assert r["quality"]["ndti"]["median"] == pytest.approx(want_ndti, abs=1e-3), name
        notes = " ".join(r["notes"])
        if name == "dn_offset.tif":
            assert "reflectance = (DN − 1000) / 10,000" in notes
        elif name == "dn.tif":
            assert "carry no processing-baseline offset" in notes


def test_reflectance_scale_cannot_tell_without_dark_surfaces():
    from terrax.processing.indices import reflectance_scale

    bright = [np.full((50, 50), v) for v in (2500.0, 3100.0)]  # desert: nothing near 1000
    scale, offset, note, kind = reflectance_scale(bright)
    assert (scale, offset, kind) == (1e-4, 0.0, "s2-unknown") and "cannot be told" in note
    assert reflectance_scale([np.full((50, 50), 0.3)])[3] == "reflectance"
    assert reflectance_scale([np.full((50, 50), 20000.0)])[3] == "landsat"  # Collection 2 Level-2: darkest 1 % above 5,000, and far brighter than cloud
    assert reflectance_scale([np.full((50, 50), 9000.0)])[3] == "s2-or-landsat"  # cloud in Sentinel-2's numbers, water in Landsat's


def test_snow_and_cloud_are_too_bright_to_be_water(client, tmp_path):
    """MNDWI is the snow index NDSI, and thick cloud also scores above 0: without a mask both read as water. Green
    reflectance above the brightness limit (0.3) leaves them out as unobserved, so a cloud on the later date is not
    "water gone"."""
    n = 60
    green, nir, swir1 = (np.full((n, n), v) for v in (0.08, 0.35, 0.20))  # vegetation
    lake = np.zeros((n, n), bool)
    lake[10:30, 10:30] = True  # 400 cells of water
    snow = np.zeros((n, n), bool)
    snow[40:50, 5:45] = True  # 400 cells of snow
    for band, w, s in ((green, 0.06, 0.80), (nir, 0.03, 0.75), (swir1, 0.012, 0.10)):
        band[lake], band[snow] = w, s
    params = {"mode": "optical", "bands": {"green": 0, "nir": 1, "swir1": 2}}
    r = run(client, "water", {"a": _tif(tmp_path, client, "snow.tif", [green, nir, swir1], 10)}, params)["result"]
    by = {c["label"]: c["pixels"] for c in r["summary"]["classes"]}
    assert by["Water"] == 400 and by["Land"] == n * n - 800  # the snow is neither
    notes = " ".join(r["notes"])
    assert "400 pixels (11 % of the observed area) are too bright to be water" in notes and "No cloud mask was named" in notes
    # A higher limit keeps the snow, which then reads as water.
    assert next(c for c in run(client, "water", {"a": _tif(tmp_path, client, "snow2.tif", [green, nir, swir1], 10)}, {**params, "brightMax": 0.9})["result"]["summary"]["classes"]
                if c["label"] == "Water")["pixels"] == 800
    # Two dates: thick cloud over the lake on the later image.
    later = [b.copy() for b in (green, nir, swir1)]
    for band, v in zip(later, (0.45, 0.45, 0.30), strict=True):
        band[5:25, 5:25] = v
    r2 = run(client, "water", {"a": _tif(tmp_path, client, "d1.tif", [green, nir, swir1], 10), "b": _tif(tmp_path, client, "d2.tif", later, 10)}, params)["result"]
    by2 = {c["label"]: c["pixels"] for c in r2["summary"]["classes"]}
    assert by2["Water gone"] == 0 and by2["Water both dates"] == 400 - 15 * 15  # the clouded part of the lake is unobserved
