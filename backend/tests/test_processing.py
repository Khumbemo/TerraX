"""Science checks on synthetic rasters and features with known answers (ported from the TypeScript tool tests)."""

import math
from datetime import date

import numpy as np
import pytest
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin

from terrax.processing import landcover, survey, terrain
from terrax.processing.climate import rainfall_summary
from terrax.processing.dates import date_from_filename
from terrax.processing.indices import INDICES
from terrax.processing.metrics import build_classification, detect_metric
from terrax.processing.rio import Raster, ground_geometry, qa_masked, sin_authalic
from terrax.processing.zonal import boundary_mask, clip_to_boundary
from terrax.tools.forest import forest
from terrax.tools.raster import rasterset
from tests.areas import REL, ground

from .conftest import SAMPLES

approx = pytest.approx
RAD = math.pi / 180
A, E2 = 6378137.0, 0.00669437999014
E, B = math.sqrt(E2), A * math.sqrt(1 - E2)
UTM46 = Transformer.from_crs(32646, 4326, always_xy=True)


def zone_area_per_radian(lat):
    """Independent closed form: ellipsoid area from the equator to latitude φ, per radian of longitude."""
    s = math.sin(lat * RAD)
    return B * B * (s / (2 * (1 - E2 * s * s)) + 1 / (4 * E) * math.log((1 + E * s) / (1 - E * s)))


def rect_area(lat1, lat2, dlon):
    return abs(zone_area_per_radian(lat2) - zone_area_per_radian(lat1)) * dlon * RAD


def tif(tmp_path, name, bands, res=30.0, epsg=32646, tie=(603000, 2846000)):
    h, w = bands[0].shape
    p = tmp_path / name
    with rasterio.open(p, "w", driver="GTiff", width=w, height=h, count=len(bands), dtype="float32", crs=f"EPSG:{epsg}", transform=from_origin(tie[0], tie[1], res, res), nodata=-9999) as d:
        for i, b in enumerate(bands, 1):
            d.write(b.astype(np.float32), i)
    return Raster(p, name)


def utm_boundary(name, e0, e1, n0, n1):
    ring = [list(UTM46.transform(e, n)) for e, n in [(e0, n0), (e1, n0), (e1, n1), (e0, n1), (e0, n0)]]
    return {"name": name, "areaM2": (e1 - e0) * (n1 - n0), "geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [ring]}}]}}


def test_authalic_latitude_gives_exact_cell_areas():
    rq = 6371007.1809
    for a, b in [(0, 1), (25, 26), (60, 61)]:
        assert rq * rq * RAD * (sin_authalic(b) - sin_authalic(a)) == approx(rect_area(a, b, 1), rel=1e-9)
    assert rect_area(0, 1, 1) / 1e6 == approx(12309, abs=2)  # 1° × 1° at the equator on WGS84


def test_geographic_raster_cell_areas(tmp_path):
    r = tif(tmp_path, "geo.tif", [np.ones((10, 10))], res=0.1, epsg=4326, tie=(94, 26))
    g = ground_geometry(r.meta, 10, 10)
    assert float((g.cell_area * 10).sum()) == approx(rect_area(25, 26, 1), rel=1e-6)


def test_survey_rectangle_bearings_and_meridian_arc():
    lat, lon, d = 25.67, 94.1, 0.01
    fc = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "box"}, "geometry": {"type": "Polygon", "coordinates": [[[lon, lat], [lon + d, lat], [lon + d, lat + d], [lon, lat + d], [lon, lat]]]}}]}
    f = survey.measure_survey("box.geojson", "GeoJSON", fc, [])["features"][0]
    assert f["area"] == approx(rect_area(lat, lat + d, d), rel=5e-4)
    # Leg 1 runs east (geodesic azimuth ≈ 90°, within 0.01° for 1 km), leg 2 due north.
    assert f["legs"][0]["bearing"] == approx(90, abs=0.01) and f["legs"][1]["bearing"] == approx(0, abs=0.01)
    assert f["legs"][1]["distance"] == approx(1108.0, abs=1.0)  # meridian arc for 0.01° at 25.7°


def test_survey_holes_csv_and_projected_coordinates():
    lat, lon = 25.67, 94.1
    outer = [[lon, lat], [lon + 0.01, lat], [lon + 0.01, lat + 0.01], [lon, lat + 0.01], [lon, lat]]
    hole = [[lon + 0.004, lat + 0.004], [lon + 0.006, lat + 0.004], [lon + 0.006, lat + 0.006], [lon + 0.004, lat + 0.006], [lon + 0.004, lat + 0.004]]
    r = survey.measure_survey("h", "GeoJSON", {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [outer, hole]}}]}, [])
    assert r["features"][0]["area"] == approx(rect_area(lat, lat + 0.01, 0.01) - rect_area(lat + 0.004, lat + 0.006, 0.002), rel=1e-3)
    csv = b"name,lat,lon,ele\nA,25.67,94.1,1400\nB,25.67,94.11,1410\nC,25.68,94.11,1420\n"
    poly, _ = survey.parse_coordinate_csv(csv, "pts.csv", True)
    line, _ = survey.parse_coordinate_csv(csv, "pts.csv", False)
    assert poly["features"][0]["geometry"]["type"] == "Polygon" and line["features"][0]["geometry"]["type"] == "LineString"
    assert survey.measure_survey("pts.csv", "CSV", poly, [])["features"][0]["elevation"] == {"min": 1400, "max": 1420}
    utm = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [603000, 2846000]}}]}
    with pytest.raises(ValueError, match="WGS84"):
        survey.measure_survey("utm.geojson", "GeoJSON", utm, [])


def test_survey_csv_reads_the_layouts_field_files_come_in():
    lat, lon = 25.67, 94.1
    corners = [(lat, lon), (lat, lon + 0.001), (lat + 0.0009, lon + 0.001), (lat + 0.0009, lon)]
    area = lambda csv, crs=None: survey.measure_survey("t", "CSV", survey.parse_coordinate_csv(csv.encode(), "t.csv", True, crs)[0], [])["features"][0]["area"]
    ref = area("lat,lon\n" + "".join(f"{a},{b}\n" for a, b in corners))
    assert ref == approx(rect_area(lat, lat + 0.0009, 0.001), rel=1e-6)
    assert area("lat;lon\n" + "".join(f"{a};{b}\n".replace(".", ",") for a, b in corners)) == approx(ref)  # semicolons and decimal commas (crashed before)
    assert area("lat\tlon\n" + "".join(f"{a}\t{b}\n" for a, b in corners)) == approx(ref)
    assert area("Latitude (deg),Longitude (deg)\n" + "".join(f"{a},{b}\n" for a, b in corners)) == approx(ref)
    assert area("lat,lon\n" + "".join(f"{a}N,{b}E\n" for a, b in corners)) == approx(ref)
    dms = lambda v, pos: f"{int(v)}°{int(v * 60 % 60)}'{v * 3600 % 60:.4f}\"{pos}"
    assert area("lat,lon\n" + "".join(f"{dms(a, 'N')},{dms(b, 'E')}\n" for a, b in corners)) == approx(ref, rel=1e-6)
    assert [survey.parse_degrees(s, "lat") for s in ("S 25.5", "25 30 36", "25:30:36", "-0°30'00\"", "25.5E", "25°70'00\"")] == [-25.5, 25.51, 25.51, -0.5, None, None]
    # A corner logged twice, and the first corner repeated at the end, measure the same and are reported.
    fc, w = survey.parse_coordinate_csv(("lat,lon\n" + "".join(f"{a},{b}\n" for a, b in [corners[0], corners[1], corners[1], *corners[2:], corners[0]])).encode(), "t.csv", True)
    assert len(fc["features"][0]["geometry"]["coordinates"][0]) == 5 and w == ["2 repeated points (the same position as the one before) were dropped."]
    # Eastings/northings: a 100 m square in UTM 46N is 10,000 m² / k² on the ground (k = UTM point scale), from a zone setting, a zone column or EPSG.
    from pyproj import Proj, Transformer
    en = "".join(f"{410000 + dx},{2840000 + dy}\n" for dx, dy in ((0, 0), (100, 0), (100, 100), (0, 100)))
    k = Proj("EPSG:32646").get_factors(*Transformer.from_crs(32646, 4326, always_xy=True).transform(410050, 2840050)).meridional_scale
    assert area("easting,northing\n" + en, "46N") == approx(10_000 / k**2, rel=1e-6)
    assert area("x,y\n" + en, "EPSG:32646") == approx(10_000 / k**2, rel=1e-6)
    assert area("Zone,Easting,Northing\n" + en.replace("\n4", "\n46N,4").replace("410000,2840000", "46N,410000,2840000", 1), None) == approx(10_000 / k**2, rel=1e-6)
    with pytest.raises(ValueError, match="UTM zone such as 46N or an EPSG code"):
        survey.parse_coordinate_csv(("easting,northing\n" + en).encode(), "t.csv", True)
    assert [survey.projected_crs(s) for s in ("46N", "utm 33 s", "EPSG:32646", "27700", "zone 61N")] == [32646, 32733, 32646, 27700, None]


def test_survey_names_the_nearest_place():
    r = survey.measure_survey("t", "GeoJSON", {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [94.1086, 25.6751]}}]}, [])
    survey.add_nearest_place(r)
    near = r["features"][0]["near"]
    assert near["name"] == "Kohima" and (survey.near_text(near) == "at Kohima" or survey.near_text(near).endswith(" of Kohima"))
    assert "- Location: " in survey.survey_markdown(r) and "may be swapped" in survey.survey_markdown(r)


def test_survey_traverse_closure_and_bowditch_adjustment(tmp_path):
    from pyproj import Transformer

    start = "25.67, 94.1"
    def trav(rows, close=True, decl=None, s=start):
        f = tmp_path / "trav.csv"
        f.write_text("From,To,Bearing,Distance\n" + "".join(f"{i + 1},{i + 2},{b},{d}\n" for i, (b, d) in enumerate(rows)))
        c: dict = {}
        fc, _, w = survey.parse_survey_file(f, "trav.csv", close, None, s, decl, c)
        return fc, w, c
    plane = Transformer.from_crs("EPSG:4326", "+proj=aeqd +lat_0=25.67 +lon_0=94.1 +datum=WGS84 +units=m", always_xy=True)
    # A square that closes exactly: 100 m legs north, east, south, west.
    fc, w, c = trav([(0, 100), (90, 100), (180, 100), (270, 100)])
    assert c["misclosure"] == approx(0, abs=1e-9) and c["precision"] is None and w == []
    f = survey.measure_survey("t", "Traverse", fc, [])["features"][0]
    assert f["area"] == approx(10_000, rel=1e-4) and [round(leg["bearing"], 2) % 360 for leg in f["legs"]] == [0, 90, 180, 270]
    # The last leg typed 99.9 m: the end misses the start by 0.1 m due east, precision 399.9 / 0.1; Bowditch moves each point west by
    # 0.1 × (distance surveyed so far ÷ 399.9).
    fc, w, c = trav([(0, 100), (90, 100), (180, 100), (270, 99.9)])
    assert c["misclosure"] == approx(0.1) and c["misclosureBearing"] == approx(90) and c["precision"] == approx(3999)
    got = [plane.transform(*q) for q in fc["features"][0]["geometry"]["coordinates"][0][:4]]
    want = [(0, 0), (-0.1 * 100 / 399.9, 100), (100 - 0.1 * 200 / 399.9, 100), (100 - 0.1 * 300 / 399.9, 0)]
    assert all(g == approx(wv, abs=1e-6) for g, wv in zip(got, want, strict=True))
    md = survey.traverse_markdown(c)
    assert "- Misclosure: 0.1 m towards 90.0°" in "\n".join(md) and "- Precision: 1 : 3,999" in "\n".join(md)
    # Quadrant and DMS bearings.
    assert [survey.parse_bearing(s) for s in ("N 45° E", "S 30°15' E", "S45W", "N 10 W", "45°30'00\"", "N 95 E", "E 45 N", "400")] == [45, 149.75, 225, 350, 45.5, None, None, None]
    _, _, cq = trav([("N 0 E", 100), ("S 90 E", 100), ("S 0 W", 100), ("N 90 W", 100)])
    assert cq["misclosure"] == approx(0, abs=1e-9)
    # Magnetic bearings with a declination of 2° east are turned 2° clockwise.
    fm, wm, _ = trav([(0, 100), (90, 100), (180, 100), (270, 100)], decl=2.0)
    fmeas = survey.measure_survey("t", "Traverse", fm, [])["features"][0]
    assert round(fmeas["legs"][0]["bearing"], 2) == 2.0 and any("true = magnetic + declination" in x for x in wm)
    # A blunder (a leg typed 50 m instead of 100 m) is called out; no start point is refused with what to give.
    _, wb, cb = trav([(0, 100), (90, 100), (180, 50), (270, 100)])
    assert cb["misclosure"] == approx(50) and any("probably mistyped" in x for x in wb)
    with pytest.raises(ValueError, match="start point as latitude, longitude"):
        trav([(0, 100), (90, 100)], s=None)


def test_elevation_profile_and_magnetic_bearings():
    coords = [[94.1 + i * 0.001, 25.67, z] for i, z in enumerate([100, 102, 101, 103, 110, 108, 120])]
    r = survey.measure_survey("walk", "GeoJSON", {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "Walk"}, "geometry": {"type": "LineString", "coordinates": coords}}]}, [])
    p = survey.elevation_profile(r["features"][0])
    assert len(p["points"]) == 7 and p["points"][6]["distance"] == approx(r["features"][0]["length"])
    assert p["gainRaw"] == approx(23) and p["lossRaw"] == approx(3)
    assert p["gain"] == approx(20) and p["loss"] == approx(0)  # 5 m threshold ignores the 2 m wiggles
    assert survey.magnetic_bearing(10, 15) == 355 and survey.magnetic_bearing(350, -15) == 5
    md = survey.survey_markdown(r, -1.2)
    assert "Bearing (magnetic)" in md and "1.2° west" in md and "ascent 20 m" in md
    assert "magnetic) |" not in survey.survey_markdown(r)


def test_ndvi_change_known_clearing(tmp_path):
    w, h = 50, 40
    before = np.full((h, w), 0.8)
    after = np.full((h, w), 0.8)
    after[10:20, 5:15] = 0.2  # 100 px cleared
    before[0, 0] = -9999  # one no-data pixel
    before[39, 40:50] = 0.2  # 10 px non-forest …
    after[39, 40:50] = 0.7  # … that regrow
    rb, ra = tif(tmp_path, "b.tif", [before]), tif(tmp_path, "a.tif", [after])
    r = forest.analyze_ndvi_change(rb, {}, ra, {}, 0.5, -0.2)
    assert r["loss"]["pixels"] == 100 and r["loss"]["ha"] == approx(ground(100 * 900 / 10000, rb), rel=REL)
    assert r["forestBefore"]["pixels"] == w * h - 1 - 10 and r["gain"]["pixels"] == 10 and r["validPixels"] == w * h - 1
    with pytest.raises(ValueError, match="different grids"):
        forest.analyze_ndvi_change(rb, {}, tif(tmp_path, "c.tif", [np.zeros((10, 10))]), {}, 0.5, -0.2)


def test_ndvi_change_reports_how_much_of_the_area_had_data(tmp_path):
    w, h = 50, 40
    before, after = np.full((h, w), 0.8), np.full((h, w), 0.8)
    before[:, :10] = np.nan  # earlier image: 400 px cloud-masked (20 %)
    after[:, 40:] = np.nan  # later image: another 400 px masked
    after[:, :5] = np.nan  # … 200 of them already empty on the earlier image
    r = forest.analyze_ndvi_change(tif(tmp_path, "b.tif", [before]), {}, tif(tmp_path, "a.tif", [after]), {}, 0.5, -0.2)
    c = r["coverage"]
    assert c["area"]["pixels"] == w * h and c["area"]["ha"] == approx(ground(w * h * 0.09, tmp_path / "b.tif"), rel=REL)
    assert (c["before"]["pixels"], c["after"]["pixels"], c["both"]["pixels"]) == (1600, 1400, 1200)
    assert c["share"] == approx({"before": 0.8, "after": 0.7, "both": 0.6}) and c["both"]["pixels"] == r["validPixels"]
    assert r["notes"][0] == c["warning"] and c["warning"].startswith("Only 60.0 % of the image had data on both dates (earlier image 80.0 %, later image 70.0 %)")
    md = forest.forest_markdown(r, ["a", "b"])
    # 1,200 cells of 30 m = 108 ha of grid, 108.06 ha of ground at this place (tests/areas.py: ground(108, raster) = 108.058).
    assert "| With data on both dates | 60.0 %: 108.06 ha (1.081 km²) |" in md and "| With data on the earlier / later image | 80.0 % / 70.0 % |" in md
    clear = forest.analyze_ndvi_change(tif(tmp_path, "c.tif", [np.full((h, w), 0.8)]), {}, tif(tmp_path, "d.tif", [np.full((h, w), 0.8)]), {}, 0.5, -0.2)
    assert "warning" not in clear["coverage"] and clear["notes"][0].startswith("100.0 % of the image had data on both dates")


def test_ndvi_change_warns_when_loss_depends_on_the_forest_threshold(tmp_path):
    before, after = np.full((20, 20), 0.8), np.full((20, 20), 0.8)
    before[10:, :] = 0.55  # 200 px of green pasture: "forest" at NDVI ≥ 0.5 but not at 0.6 …
    after[10:, :] = 0.25  # … that dries out (ΔNDVI −0.3)
    r = forest.analyze_ndvi_change(tif(tmp_path, "b.tif", [before]), {}, tif(tmp_path, "a.tif", [after]), {}, 0.5, -0.2)
    s = r["sensitivity"]
    assert [(row["forestThreshold"], row["pixels"]) for row in s["rows"]] == [(0.4, 200), (0.5, 200), (0.6, 0)] and s["rows"][1]["ha"] == approx(ground(200 * 0.09, tmp_path / "b.tif"), rel=REL)
    assert s["swing"] == 1.0 and r["notes"][0] == s["warning"]
    assert s["warning"].startswith("The loss depends strongly on the forest threshold: moving it by 0.1 changes the loss by up to 100 % (forest NDVI ≥ 0.4: 18.0 ha;")
    real = before.copy()
    real[10:, :] = 0.8  # real forest at 0.8 cleared to 0.25: the same loss at 0.4, 0.5 and 0.6
    stable = forest.analyze_ndvi_change(tif(tmp_path, "c.tif", [real]), {}, tif(tmp_path, "d.tif", [after]), {}, 0.5, -0.2)
    assert stable["sensitivity"]["swing"] == 0 and "warning" not in stable["sensitivity"]
    assert any(n.startswith("Loss at nearby forest thresholds (before the minimum mapping unit): forest NDVI ≥ 0.4: 18.0 ha;") for n in stable["notes"])


def test_hansen_loss_by_year(tmp_path):
    ly = np.zeros((10, 20))
    tc = np.full((10, 20), 80.0)
    flat_ly, flat_tc = ly.ravel(), tc.ravel()
    flat_ly[:30] = 5  # 2005
    flat_ly[30:50] = 19  # 2019
    flat_ly[50:60] = 19
    flat_tc[50:60] = 10  # below 30 % canopy: excluded
    r = forest.analyze_hansen(tif(tmp_path, "ly.tif", [ly]), tif(tmp_path, "tc.tif", [tc]), 30)
    assert [(y["year"], y["area"]["pixels"]) for y in r["byYear"]] == [(2005, 30), (2019, 20)]
    assert r["baseline"]["pixels"] == 200 - 10 and r["totalLoss"]["ha"] == approx(ground(50 * 0.09, tmp_path / "ly.tif"), rel=REL)
    with pytest.raises(ValueError, match="lossyear"):
        forest.analyze_hansen(tif(tmp_path, "bad.tif", [np.full((4, 4), 0.5)]), None, 30)


def test_terrain_tilted_planes(tmp_path):
    w, h, res = 30, 20, 30.0
    x = np.arange(w)[None, :].repeat(h, 0)
    y = np.arange(h)[:, None].repeat(w, 1)
    t = terrain.analyze_terrain(tif(tmp_path, "dem.tif", [1000 + 0.1 * x * res], res=res))
    assert t["slope"]["mean"] == approx(math.atan(0.1) / RAD, abs=1e-4)
    assert t["aspectCounts"][6] == (w - 2) * (h - 2)  # rises eastward → faces west
    assert t["relief"] == approx(0.1 * (w - 1) * res, abs=1e-3)
    t2 = terrain.analyze_terrain(tif(tmp_path, "dem2.tif", [1000 + 0.2 * y * res], res=res))
    assert t2["aspectCounts"][0] == (w - 2) * (h - 2)  # rises southward → faces north
    assert t2["slope"]["mean"] == approx(math.atan(0.2) / RAD, abs=1e-4)


def test_spectral_indices_follow_published_formulas():
    b = {k: np.array([v]) for k, v in dict(blue=0.05, green=0.08, red=0.1, nir=0.5, swir1=0.25, swir2=0.15).items()}
    v = {i.id: float(i.compute(b)[0]) for i in INDICES}
    assert v["ndvi"] == approx(0.4 / 0.6) and v["evi"] == approx(2.5 * 0.4 / (0.5 + 0.6 - 0.375 + 1))
    assert v["savi"] == approx(1.5 * 0.4 / 1.1) and v["ndwi"] == approx((0.08 - 0.5) / 0.58)
    assert v["ndmi"] == approx(0.25 / 0.75) and v["nbr"] == approx(0.35 / 0.65) and v["ndbi"] == approx(-0.25 / 0.75)


def test_rainfall_indices_use_imd_rainy_day_threshold():
    vals = [0, 0, 3, 0, 0, 0, 0, 12, 2.4, 0]
    pts = [{"time": date(2020, 6, i + 1), "value": float(v), "label": f"2020-06-{i + 1:02d}"} for i, v in enumerate(vals)]
    r = rainfall_summary(pts, "precip", 1, pts[0]["time"], pts[-1]["time"])
    assert r["total"] == approx(17.4) and r["rainyDays"] == 2 and r["wettest"]["value"] == 12
    assert r["longestDrySpell"] == 4 and r["missingDays"] == 0


def test_soil_moisture_detection_and_units():
    assert detect_metric("soil_moisture") == "soilMoisture" and detect_metric("SM") == "soilMoisture"
    c = build_classification("soil_moisture", [0.15, 0.25], (1, 1))
    assert "Moist" in c.buckets[c.classify(0.35)]["label"]
    pct = build_classification("soil_moisture", [15, 25, 35], (1, 1))
    assert "Moist" in pct.buckets[pct.classify(35)]["label"]


def test_boundary_mask_geographic_holes_and_errors(tmp_path):
    r = tif(tmp_path, "g.tif", [np.ones((100, 100))], res=0.01, epsg=4326, tie=(94, 26))
    sq = lambda x0, x1, y0, y1: [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]
    fc = lambda *rings: {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": list(rings)}}]}
    grid = r.read_bands([0])[0]
    assert boundary_mask(r, grid, {"name": "sq", "areaM2": 1, "geojson": fc(sq(94.2, 94.5, 25.3, 25.6))})[1] == 900
    holed = {"name": "sq", "areaM2": 1, "geojson": fc(sq(94.2, 94.5, 25.3, 25.6), sq(94.3, 94.4, 25.4, 25.5))}
    assert boundary_mask(r, grid, holed)[1] == 800
    assert "800 grid cells" in clip_to_boundary(r, grid, holed) and int(np.isfinite(grid.data).sum()) == 800
    with pytest.raises(ValueError, match=r"“far” does not overlap g\.tif.*clear the boundary"):
        boundary_mask(r, grid, {"name": "far", "areaM2": 1, "geojson": fc(sq(10, 11, 10, 11))})
    assert clip_to_boundary(r, grid, None) is None


def test_a_boundary_that_leaves_too_little_is_named(tmp_path):
    """A small boundary left on from another tool is the cause to name, not the file."""
    rng = np.random.default_rng(3)
    square = lambda x0, x1, y0, y1: {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}
    fc = lambda *geoms: {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"class": f"c{i}"}, "geometry": g} for i, g in enumerate(geoms)]}
    bands = [rng.uniform(0, 1, (100, 100)) for _ in range(3)]
    r = tif(tmp_path, "scene.tif", bands, res=0.01, epsg=4326, tie=(94, 26))
    plot = {"name": "plot", "areaM2": 1, "geojson": fc(square(94.201, 94.209, 25.301, 25.309))}
    named = r"boundary “plot” covers 1 pixel of scene\.tif.*too few valid pixels to {}.*Clear the boundary"
    with pytest.raises(ValueError, match=named.format("compute slope")):
        terrain.analyze_terrain(r, plot)
    with pytest.raises(ValueError, match=named.format("classify")):
        landcover.classify_land_cover(r, [0, 1, 2], 3, {}, plot)
    shapes = fc(square(94.6, 94.7, 25.6, 25.7), square(94.8, 94.9, 25.6, 25.7))
    with pytest.raises(ValueError, match=r"c0, c1.*inside the analysis boundary “plot”.*clear the boundary"):
        landcover.classify_supervised(r, [0, 1, 2], shapes, {}, "class", plot)

    # On the image, but smaller than a pixel or only over its edge: it does overlap, so that is not the reason given.
    for x0, x1, y0, y1 in ((94.2001, 94.2003, 25.3001, 25.3003), (93.9, 94.002, 25.3, 25.4)):
        small = {"name": "plot", "areaM2": 1, "geojson": fc(square(x0, x1, y0, y1))}
        reason = r"No pixel of scene\.tif has its centre inside the boundary “plot”.*Clear the boundary"
        with pytest.raises(ValueError, match=reason):
            terrain.analyze_terrain(r, small)
        with pytest.raises(ValueError, match=reason):
            boundary_mask(r, r.read_bands([0])[0], small)

    # Without a boundary the file itself is the cause, and no boundary is mentioned.
    tiny = tif(tmp_path, "tiny.tif", [b[:2, :2] for b in bands], res=0.01, epsg=4326, tie=(94, 26))
    for run in (lambda: terrain.analyze_terrain(tiny), lambda: landcover.classify_land_cover(tiny, [0, 1, 2], 5, {})):
        with pytest.raises(ValueError, match="too few valid pixels") as e:
            run()
        assert "boundary" not in str(e.value)


def test_boundary_clipping_ndvi_hansen_terrain(tmp_path):
    before, after = np.full((40, 50), 0.8), np.full((40, 50), 0.8)
    after[10:20, 5:15] = 0.2
    rb, ra = tif(tmp_path, "b.tif", [before]), tif(tmp_path, "a.tif", [after])
    plot = utm_boundary("plot", 603150, 603450, 2845400, 2845700)  # exactly the cleared block
    r = forest.analyze_ndvi_change(rb, {}, ra, {}, 0.5, -0.2, plot)
    assert r["loss"]["pixels"] == 100 and r["forestBefore"]["pixels"] == 100 and "analysis boundary “plot”" in r["notes"][0]
    half = utm_boundary("half", 603000, 603300, 2845400, 2845700)
    r2 = forest.analyze_ndvi_change(rb, {}, ra, {}, 0.5, -0.2, half)
    assert r2["loss"]["pixels"] == 50 and r2["forestBefore"]["pixels"] == 100
    assert r2["coverage"]["area"]["pixels"] == 100 and r2["coverage"]["share"]["both"] == 1.0  # the boundary, not the whole image, is the area
    assert r2["notes"][1].startswith("100.0 % inside the boundary had data on both dates")  # after the boundary note
    hr = forest.analyze_hansen(tif(tmp_path, "ly.tif", [np.full((10, 20), 10.0)]), None, 30, utm_boundary("p", 603000, 603150, 2845850, 2846000))
    assert hr["totalLoss"]["pixels"] == 25
    x = np.arange(30)[None, :].repeat(20, 0)
    t = terrain.analyze_terrain(tif(tmp_path, "dem.tif", [1000 + 3.0 * x]), utm_boundary("p", 603150, 603450, 2845550, 2845850))
    assert t["elevation"]["n"] == 100 and t["slope"]["mean"] == approx(math.atan(0.1) / RAD, abs=1e-4)
    assert t["slope"]["n"] == 64  # only interior cells have a full 3 × 3 neighbourhood


def test_dnbr_classes_follow_usgs_ranges(tmp_path):
    d = np.array([[-0.3, -0.2, 0, 0.2, 0.3, 0.5, 0.8]])  # one pixel per class
    r = forest.analyze_burn(tif(tmp_path, "pre.tif", [np.full((1, 7), 0.6)]), {}, tif(tmp_path, "post.tif", [0.6 - d]), {})
    assert r["classes"].ravel().tolist() == [1, 2, 3, 4, 5, 6, 7]
    assert r["burned"]["pixels"] == 4 and r["burned"]["ha"] == approx(ground(4 * 0.09, tmp_path / "pre.tif"), rel=REL) and r["meanDnbr"] == approx(d.mean(), abs=1e-6)


def test_dnbr_reports_how_much_of_the_area_had_data(tmp_path):
    pre, post = np.full((10, 20), 0.6), np.full((10, 20), 0.2)
    post[:, :5] = np.nan  # smoke or cloud masked on the post-fire image: 25 %
    r = forest.analyze_burn(tif(tmp_path, "pre.tif", [pre]), {}, tif(tmp_path, "post.tif", [post]), {})
    assert r["coverage"]["share"] == approx({"before": 1.0, "after": 0.75, "both": 0.75}) and r["coverage"]["both"]["pixels"] == r["validPixels"] == 150
    assert r["notes"][0].startswith("Only 75.0 % of the image had data on both dates (pre-fire image 100.0 %, post-fire image 75.0 %); burn severity is measured")
    assert "| With data on the pre-fire / post-fire image | 100.0 % / 75.0 % |" in forest.forest_markdown(r, ["pre", "post"])


def test_patch_table_and_change_histogram(tmp_path):
    before, after = np.full((20, 20), 0.8), np.full((20, 20), 0.8)
    after[2:10, 2:10] = 0.8 - 0.625  # 64 px, ΔNDVI −0.625 (mid-bin, so float32 rounding cannot move it across an edge)
    after[15, 15] = after[16, 16] = 0.8 - 0.525  # diagonal pair: one patch, ΔNDVI −0.525
    rb = tif(tmp_path, "b.tif", [before])
    r = forest.analyze_ndvi_change(rb, {}, tif(tmp_path, "a.tif", [after]), {}, 0.5, -0.2)
    h = r["histogram"]
    assert h["edges"][0] == -1.0 and h["edges"][-1] == 1.0 and len(h["counts"]) == 40 and sum(h["counts"]) == 400  # every starting-forest pixel
    assert h["counts"][7] == 64 and h["counts"][9] == 2 and h["counts"][20] == 334  # [−0.65, −0.6), [−0.55, −0.5), [0, 0.05)
    table = forest.patch_table(r, rb)
    assert [(row["patch"], row["ha"]) for row in table] == [(1, approx(ground(64 * 0.09, rb), rel=REL)), (2, approx(ground(2 * 0.09, rb), rel=REL))]
    assert table[0]["meanDelta"] == approx(-0.625, abs=1e-6) and table[1]["meanDelta"] == approx(-0.525, abs=1e-6)
    lon, lat = UTM46.transform(603000 + 6 * 30, 2846000 - 6 * 30)  # the block's centre: 6 pixels in from the corner
    assert table[0]["lon"] == approx(lon, abs=1e-6) and table[0]["lat"] == approx(lat, abs=1e-6)
    assert forest.patch_csv(table).splitlines()[0] == "patch,lat,lon,ha,meanDelta"
    mmu = forest.analyze_ndvi_change(rb, {}, tif(tmp_path, "a2.tif", [after]), {}, 0.5, -0.2, None, 0.5)
    assert [row["patch"] for row in forest.patch_table(mmu, rb)] == [1]  # the 0.18 ha pair is below the 0.5 ha unit
    ly = np.zeros((20, 20))
    ly[2:10, 2:10] = 5
    ly[2:5, 2:10] = 19  # 24 of the block's 64 cells lost in 2019: 2005 is still the main year
    hr = forest.analyze_hansen(tif(tmp_path, "ly.tif", [ly]), None, 30)
    assert [(row["mainYear"], row["ha"]) for row in forest.patch_table(hr, rb)] == [(2005, approx(ground(64 * 0.09, rb), rel=REL))]
    br = forest.analyze_burn(tif(tmp_path, "pre.tif", [np.full((20, 20), 0.6)]), {}, tif(tmp_path, "post.tif", [np.where(before > 0, 0.6, 0) - np.pad(np.full((4, 4), 0.5), ((1, 15), (1, 15)))]), {})
    assert br["histogram"]["what"] == "dNBR" and br["histogram"]["counts"][30] == 16  # dNBR 0.5 is in [0.5, 0.55)
    assert [(row["ha"], row["meanDnbr"]) for row in forest.patch_table(br, rb)] == [(approx(ground(16 * 0.09, rb), rel=REL), approx(0.5, abs=1e-6))]


def test_minimum_mapping_unit_and_loss_polygons(tmp_path):
    before, after = np.full((20, 20), 0.8), np.full((20, 20), 0.8)
    after[2:10, 2:10] = 0.2  # 64 px = 5.76 ha
    after[15, 15] = after[16, 16] = 0.2  # diagonal neighbours: one 0.18 ha patch
    rb, ra = tif(tmp_path, "b.tif", [before]), tif(tmp_path, "a.tif", [after])
    full = forest.analyze_ndvi_change(rb, {}, ra, {}, 0.5, -0.2)
    assert full["loss"]["pixels"] == 66 and full["patches"]["count"] == 2 and full["patches"]["largest"]["ha"] == approx(ground(5.76, rb), rel=REL)
    mmu = forest.analyze_ndvi_change(rb, {}, ra, {}, 0.5, -0.2, None, 0.5)
    assert mmu["loss"]["pixels"] == 64 and mmu["patches"]["removedPatches"] == 1 and mmu["forestBefore"]["pixels"] == 400
    assert any("Minimum mapping unit 0.5 ha" in n for n in mmu["notes"])
    ly = np.zeros((20, 20))
    ly[2:10, 2:10] = 5
    ly[15, 15] = 19
    hr = forest.analyze_hansen(tif(tmp_path, "ly.tif", [ly]), None, 30, None, 0.5)
    assert [(y["year"], y["area"]["pixels"]) for y in hr["byYear"]] == [(2005, 64)]
    polys = forest.loss_polygons(full, rb)["fc"]["features"]
    assert len(polys) == 2 and sum(f["properties"]["area_ha"] for f in polys) == approx(ground(66 * 0.09, rb), abs=1e-3)
    ring = polys[0]["geometry"]["coordinates"][0][0]
    lon, lat = ring[0]
    assert 94 < lon < 94.2 and 25.6 < lat < 25.8
    lons = [p[0] for p in ring]
    assert (max(lons) - min(lons)) * 111_320 * math.cos(lat * RAD) == approx(240, abs=3)  # 8 × 30 m


def test_quality_masks_and_file_dates():
    assert qa_masked("scl", np.array([0, 1, 3, 8, 9, 10, 11], float)).all()
    assert not qa_masked("scl", np.array([2, 4, 5, 6, 7], float)).any()
    assert qa_masked("landsat", np.array([21824, 1 << 3, 1 << 4, 1 << 7], float)).tolist() == [False, True, True, False]
    assert qa_masked("scl", np.array([np.nan])).all()
    assert date_from_filename("S2_2024-03-15_ndvi.tif") == date(2024, 3, 15)
    assert date_from_filename("LC09_L2SP_135042_20240315_02_T1.tif") == date(2024, 3, 15)
    assert date_from_filename("ndvi_2024_075.tif") == date(2024, 3, 15)
    assert date_from_filename("scene.tif") is None and date_from_filename("ndvi_20241399.tif") is None


def test_qa_mask_removes_cloudy_pixels(tmp_path):
    v = np.where(np.arange(100).reshape(10, 10) < 50, 1.0, 100.0)
    scl = np.where(np.arange(100).reshape(10, 10) < 50, 4.0, 9.0)  # cloud on the second half
    ds, _ = rasterset.dataset(tif(tmp_path, "qa.tif", [v, scl]), {"mode": "band", "band": 0, "qa": {"band": 1, "kind": "scl"}})
    assert ds["validPixels"] == 50 and ds["stats"]["mean"] == 1 and any("removed 50.0 %" in x for x in ds["hints"])


def test_multi_date_series_declines(tmp_path):
    dates = ["2019-03-10", "2020-03-14", "2021-03-09", "2022-03-12", "2023-03-15", "2024-03-11"]
    rs = [Raster(SAMPLES / f"series_ndvi_{d}_synthetic.tif") for d in reversed(dates)]
    r = rasterset.analyze_stack(rs, "ndvi", {})
    assert [x["date"] for x in r["rows"]] == dates
    assert all(r["rows"][i]["mean"] < r["rows"][i - 1]["mean"] for i in range(1, 6))
    assert r["trend"]["direction"] == "decreasing" and r["trend"]["p"] < 0.05 and r["trend"]["s"] == -15
    with pytest.raises(ValueError, match=r"No date found in: nodate\.tif"):
        rasterset.analyze_stack([rs[0], tif(tmp_path, "nodate.tif", [np.zeros((4, 4))])], None, {})


def test_land_cover_on_synthetic_scene():
    res = landcover.classify_land_cover(Raster(SAMPLES / "satellite_4band_synthetic.tif"), [0, 1, 2, 3], 4, {"blue": 0, "green": 1, "red": 2, "nir": 3})
    st = res["stats"]
    assert len(st) == 4 and sum(c["share"] for c in st) == approx(1) and sum(c["ha"] for c in st) == approx(ground(240 * 200 * 0.09, SAMPLES / "satellite_4band_synthetic.tif"), rel=REL)
    assert st[0]["ndvi"] < 0 and st[0]["suggestion"] == "Water" and st[3]["ndvi"] > 0.5  # sorted by NDVI: the river first
    assert int((res["classes"] == 0).sum()) == 0


def test_geographic_cell_spacing_matches_geodesic_distances():
    """One arc-second cells from the equator to 75°: the spacing (used for slopes) is the ellipsoid's, within 1e-6 of
    pyproj's geodesic distance; a sphere of the authalic radius was off by up to 0.6 % (0.36 % east–west at 60°)."""
    from pyproj import Geod

    from terrax.processing.rio import Meta

    g = Geod(ellps="WGS84")
    d = 1 / 3600
    for lat in (0.0, 30.0, 60.0, 75.0):
        meta = Meta("t.tif", 0, 3, 3, 1, None, (10.0, lat - 1.5 * d, 10.0 + 3 * d, lat + 1.5 * d), 4326, True, None, None, (d, d), [], "float32")
        geo = ground_geometry(meta, 3, 3)
        _, _, ew = g.inv(10.0, lat, 10.0 + d, lat)
        _, _, ns = g.inv(10.0, lat - d / 2, 10.0, lat + d / 2)
        assert geo.dx[1] == approx(ew, rel=1e-6) and geo.dy[1] == approx(ns, rel=1e-6), lat


def test_ndvi_change_with_yearly_images_counts_clearing_that_regrew(tmp_path):
    """Shifting cultivation: cut in year 2, regrown by the last date. Two dates miss it; the yearly steps catch it."""
    w, h = 40, 30
    y0 = np.full((h, w), 0.8)
    y1, y2, y3 = y0.copy(), y0.copy(), y0.copy()
    y1[0:10, 0:10] = 0.3  # 100 px cut in step 1 (y0 -> y1) …
    y2[0:10, 0:10] = 0.5  # … still 0.3 below the start a year later, so the drop lasted …
    y3[0:10, 0:10] = 0.8  # … back to the start by the last date
    y2[20:25, 20:30] = 0.4  # 50 px cut in step 2 and still cut at the end
    y3[20:25, 20:30] = 0.45
    y1[25:30, 0:4] = np.nan  # 20 px with no data in the middle: compared across the gap (y0 -> y2)
    y2[25:30, 0:4] = 0.5
    y3[25:30, 0:4] = 0.55
    y2[0, 39] = 0.7  # a slow decline: 0.25 over two dates, but no single step of 0.2, so only the two-date rule counts it
    y3[0, 39] = 0.55
    y1[10:15, 30:40] = 0.3  # 50 px dip in one image only (an unmasked cloud): loss only when every drop counts
    y3[28:30, 30:40] = 0.3  # 20 px cut into the last image: nothing after it to check, so it counts
    first, last = tif(tmp_path, "s2_2018-01-04.tif", [y0]), tif(tmp_path, "s2_2021-01-03.tif", [y3])
    mids = [(tif(tmp_path, "s2_2019-01-24.tif", [y1]), {}), (tif(tmp_path, "s2_2020-01-14.tif", [y2]), {})]
    two = forest.analyze_ndvi_change(first, {}, last, {}, 0.5, -0.2)
    assert two["loss"]["pixels"] == 50 + 20 + 1 + 20 and two["lossBySteps"] is None
    r = forest.analyze_ndvi_change(first, {}, last, {}, 0.5, -0.2, between=mids)
    assert r["loss"]["pixels"] == 100 + 50 + 20 + 20
    assert [(s["from"], s["to"], s["pixels"]) for s in r["lossBySteps"]] == [
        ("s2_2018-01-04.tif", "s2_2019-01-24.tif", 100), ("s2_2019-01-24.tif", "s2_2020-01-14.tif", 50 + 20), ("s2_2020-01-14.tif", "s2_2021-01-03.tif", 20)]
    assert any("A drop counts only if it lasts" in n for n in r["notes"])
    every = forest.analyze_ndvi_change(first, {}, last, {}, 0.5, -0.2, between=mids, lasting=False)
    assert [s["pixels"] for s in every["lossBySteps"]] == [100 + 50, 50 + 20, 20] and any("Every drop counts" in n for n in every["notes"])
    assert sum(s["ha"] for s in r["lossBySteps"]) == approx(r["loss"]["ha"])
    assert r["gain"] == two["gain"] and r["forestBefore"]["pixels"] == two["forestBefore"]["pixels"]
    assert any("from any image to the next one with data" in n for n in r["notes"])
    md = forest.forest_markdown(r, ["a", "b"])
    assert "Forest loss (ΔNDVI ≤ -0.2 in any step)" in md and "| s2_2018-01-04.tif | s2_2019-01-24.tif | " in md
    # Loss patches below the minimum mapping unit become stable forest and leave the per-step areas too.
    small = forest.analyze_ndvi_change(first, {}, last, {}, 0.5, -0.2, between=mids, mmu_ha=ground(25 * 900 / 10000, first) * 1.001)
    assert small["loss"]["pixels"] == 100 + 50 and [s["pixels"] for s in small["lossBySteps"]] == [100, 50, 0]
    # A dip that half-recovers, still 0.2 below the start in the next image, lasted.
    y1b = y0.copy()
    y1b[5:15, 15:20] = 0.3
    y2b = y0.copy()
    y2b[5:15, 15:20] = 0.55
    held = [(tif(tmp_path, "s2_2019-01-25.tif", [y1b]), {}), (tif(tmp_path, "s2_2020-01-15.tif", [y2b]), {})]
    assert [s["pixels"] for s in forest.analyze_ndvi_change(first, {}, tif(tmp_path, "s2_2021-01-04.tif", [y0]), {}, 0.5, -0.2, between=held)["lossBySteps"]] == [50, 0, 0]
    with pytest.raises(ValueError, match="different grid"):
        forest.analyze_ndvi_change(first, {}, last, {}, 0.5, -0.2, between=[(tif(tmp_path, "s2_2019-06-01.tif", [np.zeros((10, 10))]), {})])
