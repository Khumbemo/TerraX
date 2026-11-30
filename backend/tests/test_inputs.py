"""Clear messages for inputs a user can get wrong: a missing file, the same image for both dates, an empty upload."""

import pytest

from tests.test_accounts import new_client, sample


@pytest.fixture()
def client():
    from terrax.api.main import app

    return new_client(app)


def _run(c, tool: str, inputs: dict, params: dict | None = None) -> dict:
    r = c.post("/api/jobs", json={"tool": tool, "inputs": inputs, "params": params or {}})
    assert r.status_code < 400, r.text
    return r.json()


def test_a_missing_input_is_named_as_on_screen(client):
    a = sample(client, "forest_ndvi_2016_synthetic.tif")
    j = _run(client, "forest", {"a": a})
    assert j["state"] == "error" and j["error"] == "Choose the later image."
    j = _run(client, "terrain", {})
    assert j["state"] == "error" and "elevation model" in j["error"]


@pytest.mark.parametrize(("tool", "first", "second", "name"), [
    ("forest", "a", "b", "forest_ndvi_2016_synthetic.tif"),
    ("radar", "before", "after", "s1_vv_vh_2023-01-08_synthetic.tif"),
    ("water", "a", "b", "lakes_6band_synthetic.tif"),
])
def test_the_same_image_for_both_dates_is_refused(client, tool, first, second, name):
    f = sample(client, name)
    j = _run(client, tool, {first: f, second: f})
    assert j["state"] == "error" and "same file" in j["error"], j
    # The same picture uploaded twice is two uploads with the same contents.
    j = _run(client, tool, {first: f, second: sample(client, name)})
    assert j["state"] == "error" and "same file" in j["error"], j


def test_an_empty_upload_is_refused(client):
    r = client.post("/api/files", files={"file": ("scene.tif", b"", "image/tiff")})
    assert r.status_code == 400 and "scene.tif is empty" in r.json()["detail"]


def test_carbon_counts_plants_and_rows_without_a_diameter_separately(client):
    j = _run(client, "carbon", {"file": sample(client, "forest_capture_inventory_synthetic.csv")})
    assert j["state"] == "done"
    # Five seedling rows, each recording twelve seedlings.
    assert "60 plants in 5 rows without a diameter" in j["result"]["markdown"]


def _upload(client, name, body: bytes, mime="text/csv") -> str:
    r = client.post("/api/files", files={"file": (name, body, mime)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_carbon_leaves_out_unreadable_and_impossible_diameters(client):
    csv = b"Plot,Size,Species,DBH,Height\nP1,400,A,30,20\nP1,400,A,abc,10\nP1,400,A,-5,10\nP1,400,A,2000,30\nP1,400,A,250,40\n"
    j = _run(client, "carbon", {"file": _upload(client, "trees.csv", csv)})
    assert j["state"] == "done", j
    r = j["result"]["carbon"]
    assert r["live"]["trees"] == 2  # 30 cm and 250 cm
    assert r["excluded"]["badDiameterRows"] == 2 and r["excluded"]["implausible"] == 1 and r["excluded"]["large"] == 1
    md = j["result"]["markdown"]
    assert "2 rows had a diameter or girth that is not a number or is negative" in md
    assert "1 stem with DBH above 1500 cm was left out" in md


def test_carbon_refuses_an_image(client):
    j = _run(client, "carbon", {"file": sample(client, "forest_ndvi_2016_synthetic.tif")})
    assert j["state"] == "error" and "is not a table" in j["error"], j


def test_residential_refuses_the_same_image_twice(client):
    a = sample(client, "plot_2019-02-10_synthetic.tif")
    images = [{"file": a, "label": "A", "date": "2019-02-10"}, {"file": sample(client, "plot_2019-02-10_synthetic.tif"), "label": "B", "date": "2024-02-08"}]
    j = _run(client, "residential", {}, {"mode": "photo", "images": images})
    assert j["state"] == "error" and "are the same image" in j["error"], j
    j = _run(client, "residential", {}, {"mode": "photo", "images": [{"file": a}, {"file": ""}]})
    assert j["state"] == "error" and "One of the images is missing" in j["error"], j


def test_residential_refuses_mixed_or_coarse_images(client):
    from tests.test_tools import run as run_ok

    bnd = run_ok(client, "survey", {"file": sample(client, "plot_boundary_synthetic.geojson")})["boundary"]
    images = [{"file": sample(client, "plot_2019-02-10_synthetic.tif"), "date": "2019-02-10"}, {"file": sample(client, "forest_ndvi_2016_synthetic.tif"), "date": "2024-01-01"}]
    j = _run(client, "residential", {}, {"mode": "geo", "images": images, "boundary": bnd})
    assert j["state"] == "error" and "has a single band but" in j["error"], j
    images = [{"file": sample(client, "forest_ndvi_2016_synthetic.tif"), "date": "2016-01-01"}, {"file": sample(client, "forest_ndvi_2024_synthetic.tif"), "date": "2024-01-01"}]
    j = _run(client, "residential", {}, {"mode": "geo", "images": images, "boundary": bnd})
    assert j["state"] == "error" and "too coarse for a property" in j["error"], j


def test_weather_table_without_numbers_is_refused(client):
    j = _run(client, "table", {"file": _upload(client, "stations.csv", b"date,station\n2020-01-01,A\n2020-02-01,B\n")})
    assert j["state"] == "error" and "has no columns of numbers" in j["error"], j


@pytest.mark.parametrize(("name", "phrase"), [
    ("satellite_4band_synthetic.tif", "does not look like radar backscatter"),
    ("forest_ndvi_2016_synthetic.tif", "has 1 band; radar analysis needs two"),
])
def test_radar_refuses_files_that_are_not_backscatter(client, name, phrase):
    j = _run(client, "radar", {"before": sample(client, name)})
    assert j["state"] == "error" and phrase in j["error"], j


@pytest.mark.parametrize(("name", "mode", "phrase"), [
    ("terrain_dem_synthetic.tif", "optical", "so it is not a water index"),
    ("satellite_4band_synthetic.tif", "radar", "does not look like radar backscatter"),
])
def test_water_refuses_layers_of_the_wrong_kind(client, name, mode, phrase):
    j = _run(client, "water", {"a": sample(client, name)}, {"mode": mode, "vv": 0})
    assert j["state"] == "error" and phrase in j["error"], j


@pytest.mark.parametrize(("inputs", "phrase"), [
    ({"chm": "satellite_4band_synthetic.tif"}, "not a canopy height model"),
    ({"chm": "terrain_dem_synthetic.tif"}, "not a canopy height model"),
    ({"dsm": "terrain_dem_synthetic.tif", "dtm": "terrain_dem_synthetic.tif"}, "are the same file"),
])
def test_canopy_refuses_layers_that_are_not_heights(client, inputs, phrase):
    ids = {}
    for k, v in inputs.items():
        ids[k] = ids.get("dsm") if k == "dtm" and v == inputs.get("dsm") else sample(client, v)
    j = _run(client, "canopy", ids)
    assert j["state"] == "error" and phrase in j["error"], j


def test_canopy_warns_when_values_look_like_an_index(client):
    j = _run(client, "canopy", {"chm": sample(client, "forest_ndvi_2016_synthetic.tif")})
    assert j["state"] == "done" and "is 1 or lower" in j["result"]["markdown"]


def test_terrain_refuses_an_image_and_warns_on_index_values(client):
    j = _run(client, "terrain", {"dem": sample(client, "satellite_4band_synthetic.tif")})
    assert j["state"] == "error" and "looks like an image rather than an elevation model" in j["error"], j
    j = _run(client, "terrain", {"dem": sample(client, "forest_ndvi_2016_synthetic.tif")})
    assert j["state"] == "done" and "Every value lies between −1 and 1" in j["result"]["markdown"]


def test_photo_compared_with_itself_is_refused(client):
    j = _run(client, "photo", {"photo": sample(client, "aerial_photo_synthetic.png"), "other": sample(client, "aerial_photo_synthetic.png")})
    assert j["state"] == "error" and "same file" in j["error"], j

