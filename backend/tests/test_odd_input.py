"""Requests and files a program, or an unusual name, can send: each gets an answer that says what is wrong with it."""

import pytest

from tests.conftest import SAMPLES
from tests.test_accounts import new_client, signup, uniq
from tests.test_tools import sample


def test_a_long_file_name_keeps_its_extension(client):
    from terrax import storage

    long = "Kohima_" + "a" * 300 + ".tif"
    assert storage.safe_name(long).endswith("a.tif") and len(storage.safe_name(long)) == 180
    assert storage.safe_name("b" * 300) == "b" * 180 and storage.safe_name("c." + "d" * 300) == "c." + "d" * 178
    r = client.post("/api/files", files={"file": (long, (SAMPLES / "terrain_dem_synthetic.tif").read_bytes())})
    assert r.status_code == 201 and r.json()["kind"] == "raster"
    assert client.post("/api/jobs", json={"tool": "terrain", "inputs": {"dem": r.json()["id"]}}).json()["state"] == "done"


RING = [[94.1, 25.6], [94.11, 25.6], [94.11, 25.61], [94.1, 25.6]]


@pytest.mark.parametrize("geometry", [
    {"type": "Polygon", "coordinates": [[["a", "b"], ["c", "d"], ["e", "f"], ["a", "b"]]]},
    {"type": "Polygon", "coordinates": [RING[:2]]}, {"type": "Polygon", "coordinates": "text"}, {"type": "Polygon"}, {"type": "Polygon", "coordinates": []},
    {"type": "Polygon", "coordinates": [[[None, None]] * 4]}, {"type": "MultiPolygon", "coordinates": [[1]]}, "Polygon", ["Polygon"],
])
def test_a_damaged_area_to_watch_is_refused(geometry):
    from terrax.api.main import app

    c = new_client(app)
    signup(c, uniq("area"))
    r = c.post("/api/monitors", json={"geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": geometry}]}})
    assert r.status_code == 400 and "polygon" in r.json()["detail"], r.text


def test_features_that_are_not_a_list_are_refused():
    from terrax.api.main import app

    c = new_client(app)
    signup(c, uniq("area"))
    for features in (5, "x", {"a": 1}):
        r = c.post("/api/monitors", json={"geojson": {"type": "FeatureCollection", "features": features}})
        assert r.status_code == 400 and "polygon" in r.json()["detail"], r.text


IMG, DEM, NDVI = "satellite_4band_synthetic.tif", "terrain_dem_synthetic.tif", "forest_ndvi_2016_synthetic.tif"
ODD = [5, "text", [1], {"a": [1]}, True, None]
BAD_SHAPES = [{"type": "Polygon", "coordinates": [[["a", "b"], ["c", "d"], ["e", "f"], ["a", "b"]]]}, {"type": "Polygon", "coordinates": 5}, {"type": "Polygon"}, [1],
              {"type": "MultiPolygon", "coordinates": [[1]]}, {"type": "Polygon", "coordinates": [[[None, None]] * 4]}, {"type": ["Polygon"]}, {"type": "GeometryCollection", "geometries": 5}]
#: The right kind outside, the wrong one inside.
LISTS = [[[1]], [{"file": 5}, {"file": ["x"]}], ["a", "b", "c"], [None, None, None]]
NAMES = [{"red": [1], "green": {}, "nir": "x"}, {"red": -5, "green": 99, "nir": 3}, {"Forest": [1]}, {"vv": [1], "vh": "x"},
         {"band": [1], "kind": "scl"}, {"band": 99, "kind": "scl"}, {"band": 1, "kind": ["scl"]}]
VIEWS = [{"mode": "band", "band": "x"}, {"mode": "band", "band": [1]}, {"mode": "band"}, {"mode": [1]}, {"mode": "index", "index": [1], "bands": 5}, {"mode": "band", "band": 0, "qa": 5}]
SHAPES = [{"type": "FeatureCollection", "features": 5}, {"type": "FeatureCollection", "features": [5, None, {}]}, {"type": "Feature", "geometry": 5},
          {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": [1], "geometry": None}]},
          *({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": g}]} for g in BAD_SHAPES)]
NESTED = {"labels": LISTS, "images": LISTS, "outline": LISTS, "bands": LISTS + NAMES, "view": VIEWS, "geojson": SHAPES,
          **dict.fromkeys(("densities", "forestMap", "emissions", "qa", "roles", "radarBands", "settings"), NAMES)}


@pytest.mark.parametrize(("tool", "inputs", "params", "key"), [
    ("carbon", {"file": NDVI}, {"mode": "biomass"}, "densities"), ("carbon", {"file": NDVI}, {}, "forestType"), ("carbon", {"file": NDVI}, {}, "rootShoot"),
    ("forest", {"a": NDVI, "b": "forest_ndvi_2024_synthetic.tif"}, {}, "mode"), ("forest", {"a": NDVI, "b": "forest_ndvi_2024_synthetic.tif"}, {}, "forestMap"),
    ("forest", {"a": NDVI, "b": "forest_ndvi_2024_synthetic.tif"}, {}, "emissions"),
    ("landcover", {"file": IMG}, {"bands": [0, 1]}, "labels"), ("landcover", {"file": IMG}, {"bands": [0, 1]}, "qa"), ("landcover", {"file": IMG}, {"bands": [0, 1]}, "roles"),
    ("landcover", {"file": IMG}, {}, "bands"), ("landcover", {"file": IMG}, {"bands": [0, 1]}, "k"), ("landcover", {"file": IMG}, {"bands": [0, 1]}, "method"),
    ("landcover", {"file": IMG}, {"bands": [0, 1]}, "radarBands"),
    ("raster", {"file": IMG}, {}, "view"), ("raster", {"file": IMG}, {}, "qa"), ("stack", {"files": ["series_ndvi_2019-03-10_synthetic.tif", "series_ndvi_2020-03-14_synthetic.tif"]}, {}, "index"),
    ("water", {"a": IMG}, {}, "bands"), ("water", {"a": IMG}, {}, "qa"), ("water", {"a": IMG}, {}, "mode"), ("water", {"a": IMG}, {}, "threshold"),
    ("terrain", {"dem": DEM}, {}, "method"), ("table", {"file": "monthly_climate_1990_2024_synthetic.csv"}, {}, "focus"),
    ("survey", {}, {"name": "x"}, "geojson"), ("survey", {"file": "survey_plot_synthetic.geojson"}, {}, "declination"),
    ("residential", {}, {}, "images"), ("residential", {}, {"mode": "photo"}, "settings"), ("residential", {}, {"mode": "photo"}, "outline"), ("residential", {}, {"mode": "photo"}, "base"),
    ("radar", {"before": "s1_vv_vh_2023-01-08_synthetic.tif"}, {}, "vv"), ("radar", {"before": "s1_vv_vh_2023-01-08_synthetic.tif"}, {}, "window"),
    ("radar", {"before": "s1_vv_vh_2023-01-08_synthetic.tif"}, {}, "scale"),
])
def test_a_setting_of_the_wrong_kind_does_not_break_the_analysis(client, tool, inputs, params, key):
    ids = {k: [sample(client, n) for n in v] if isinstance(v, list) else sample(client, v) for k, v in inputs.items()}
    if tool == "residential" and key != "images":
        params = params | {"images": [{"file": sample(client, n), "date": d} for n, d in (("plot_2019-02-10_synthetic.tif", "2019"), ("plot_2024-02-08_synthetic.tif", "2024"))]}
    for odd in ODD + NESTED.get(key, []):
        r = client.post("/api/jobs", json={"tool": tool, "inputs": ids, "params": params | {key: odd}}).json()
        assert "unexpectedly" not in str(r.get("message")), (key, odd, r.get("message"))


@pytest.mark.parametrize("tool", ["terrain", "raster"])
def test_a_damaged_boundary_does_not_break_the_analysis(client, tool):
    fid = sample(client, DEM)
    for gj in ODD + SHAPES:
        for area in (None, [1]):
            r = client.post("/api/jobs", json={"tool": tool, "inputs": {"dem" if tool == "terrain" else "file": fid}, "params": {"boundary": {"geojson": gj, "areaM2": area}}}).json()
            assert r["state"] == "error" or not gj, (gj, r["state"])
            assert "unexpectedly" not in str(r.get("message")), (gj, area, r.get("message"))


def test_a_boundary_file_with_an_empty_shape_beside_the_real_one_still_works(client):
    fid = sample(client, DEM)
    (s, w), (n, e) = client.get(f"/api/files/{fid}").json()["meta"]["latLngBounds"]
    ring = [[w, s], [(w + e) / 2, s], [(w + e) / 2, n], [w, n], [w, s]]
    feats = [{"type": "Feature", "properties": None, "geometry": g} for g in ({"type": "Point", "coordinates": []}, None, {"type": "Polygon", "coordinates": [ring]})]
    job = client.post("/api/jobs", json={"tool": "terrain", "inputs": {"dem": fid}, "params": {"boundary": {"name": "Half", "geojson": {"type": "FeatureCollection", "features": feats}}}}).json()
    assert job["state"] == "done", job.get("message")


@pytest.mark.parametrize(("tool", "slots"), [("canopy", ("dsm", "chm", "dtm")), ("carbon", ("file",)), ("photo", ("photo",)), ("raster", ("file",)), ("terrain", ("dem",)), ("water", ("a", "b")),
                                             ("table", ("file",)), ("survey", ("file",)), ("stack", ("files",)), ("landcover", ("file", "training")), ("radar", ("before", "after")),
                                             ("forest", ("a", "b", "hansen", "forestMap", "between"))])
def test_an_input_of_the_wrong_kind_does_not_break_the_analysis(client, tool, slots):
    for slot in slots:
        for odd in (5, [5], {"a": 1}, True, [None], [["x"]]):
            r = client.post("/api/jobs", json={"tool": tool, "inputs": {slot: odd}, "params": {}}).json()
            assert "unexpectedly" not in str(r.get("message")), (slot, odd, r.get("message"))
