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
