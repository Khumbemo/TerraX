import pytest

from tests.areas import REL, ground
from tests.conftest import SAMPLES


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] and body["eager"] is True and "forest" in body["tools"]


def test_upload_describe_and_forest_job(client, sample):
    with open(sample("forest_ndvi_2016_synthetic.tif"), "rb") as fh:
        a = client.post("/api/files", files={"file": ("before.tif", fh, "image/tiff")}).json()
    assert a["kind"] == "raster" and a["meta"]["bands"] == 1 and a["meta"]["epsg"] == 32646
    b = client.post("/api/samples", json={"name": "forest_ndvi_2024_synthetic.tif"}).json()
    assert b["sample"] is True
    job = client.post("/api/jobs", json={"tool": "forest", "inputs": {"a": a["id"], "b": b["id"]}, "params": {"mode": "ndvi"}}).json()
    assert job["state"] == "done", job
    res = job["result"]
    # 184.05 ha of UTM grid (20,450 cells of 30 m) is 184.15 ha of ground there (tests/areas.py).
    assert res["result"]["loss"]["ha"] == pytest.approx(ground(184.05, SAMPLES / "forest_ndvi_2016_synthetic.tif"), rel=REL)
    assert "| Forest loss (ΔNDVI ≤ -0.2) | 184.15 ha (1.841 km²) |" in res["markdown"]
    img = client.get(res["map"]["image"]["url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    poly = client.get(res["downloads"][0]["url"]).json()
    assert len(poly["features"]) == 5


def test_job_errors_are_reported(client, sample):
    a = client.post("/api/samples", json={"name": "forest_ndvi_2016_synthetic.tif"}).json()
    job = client.post("/api/jobs", json={"tool": "forest", "inputs": {"a": a["id"]}, "params": {"mode": "ndvi"}}).json()
    assert job["state"] == "error" and "Choose the later image" in job["message"]
    b = client.post("/api/samples", json={"name": "forest_ndvi_2024_synthetic.tif"}).json()
    bad = client.post("/api/jobs", json={"tool": "forest", "inputs": {"a": a["id"], "b": b["id"]}, "params": {"mode": "ndvi", "lossThreshold": 0.3}}).json()
    assert bad["state"] == "error" and "below 0" in bad["message"]
    assert client.get("/api/jobs/" + "0" * 32).status_code == 404
    assert client.post("/api/jobs", json={"tool": "nope"}).status_code == 400
    assert client.post("/api/samples", json={"name": "../../etc/passwd"}).status_code == 404


def test_dot_names_cannot_reach_folders(client, sample):
    from terrax import storage

    assert storage.safe_name("..") == "file" and storage.safe_name("a/../..") == "file" and storage.safe_name(".env") == ".env"
    a = client.post("/api/samples", json={"name": "forest_ndvi_2016_synthetic.tif"}).json()
    b = client.post("/api/samples", json={"name": "forest_ndvi_2024_synthetic.tif"}).json()
    job = client.post("/api/jobs", json={"tool": "forest", "inputs": {"a": a["id"], "b": b["id"]}, "params": {"mode": "ndvi"}}).json()
    assert job["state"] == "done"
    assert client.get(f"/api/jobs/{job['id']}/artifacts/%2E%2E").status_code == 404
    up = client.post("/api/files", files={"file": ("..", b"x,y\n1,2\n", "text/csv")})
    assert up.status_code in (200, 201, 400) and (up.status_code == 400 or up.json()["name"] == "file")


def test_forest_lines_up_a_second_image_on_another_grid(client, sample, tmp_path):
    """A later image cropped (another extent, same pixels) is resampled onto the earlier one's grid: inside the overlap the
    values are unchanged, so the result equals the one computed directly with the cropped-away part empty."""
    import numpy as np
    import rasterio
    from rasterio.windows import Window

    from terrax.processing.rio import Raster
    from terrax.tools.forest import forest

    later = sample("forest_ndvi_2024_synthetic.tif")
    with rasterio.open(later) as s:
        prof, win = s.profile, Window(5, 0, s.width - 5, s.height - 4)  # drop 5 columns on the left, 4 rows at the bottom
        crop, crop_tr, full = s.read(1, window=win).astype("float32"), s.window_transform(win), s.read(1).astype("float32")
    cropped = tmp_path / "later_2024_cropped.tif"
    prof.update(width=crop.shape[1], height=crop.shape[0], transform=crop_tr, dtype="float32", nodata=float("nan"))
    with rasterio.open(cropped, "w", **prof) as d:
        d.write(crop, 1)
    masked = full.copy()
    masked[:, :5] = np.nan
    masked[-4:, :] = np.nan
    expected_path = tmp_path / "later_2024_masked.tif"
    prof.update(width=full.shape[1], height=full.shape[0], transform=rasterio.open(later).transform)
    with rasterio.open(expected_path, "w", **prof) as d:
        d.write(masked, 1)
    earlier = sample("forest_ndvi_2016_synthetic.tif")
    expected = forest.analyze_ndvi_change(Raster(earlier), {}, Raster(expected_path), {}, 0.5, -0.2)

    a = client.post("/api/samples", json={"name": "forest_ndvi_2016_synthetic.tif"}).json()
    with open(cropped, "rb") as fh:
        b = client.post("/api/files", files={"file": ("later_2024_cropped.tif", fh, "image/tiff")}).json()
    job = client.post("/api/jobs", json={"tool": "forest", "inputs": {"a": a["id"], "b": b["id"]}, "params": {"mode": "ndvi"}}).json()
    assert job["state"] == "done", job
    r = job["result"]["result"]
    assert r["notes"][0].startswith("The later image (later_2024_cropped.tif") and "resampled onto the earlier image's grid" in r["notes"][0]
    assert r["loss"]["pixels"] == expected["loss"]["pixels"] and r["forestBefore"]["pixels"] == expected["forestBefore"]["pixels"]
    assert r["coverage"]["after"]["pixels"] == expected["coverage"]["after"]["pixels"] < r["coverage"]["area"]["pixels"]  # the cropped strips have no data

    far = tmp_path / "later_2024_far.tif"
    with rasterio.open(later) as s:
        p2 = s.profile
        p2.update(transform=rasterio.Affine(s.transform.a, 0, s.transform.c + 1e6, 0, s.transform.e, s.transform.f))
        with rasterio.open(far, "w", **p2) as d:
            d.write(s.read())
    with open(far, "rb") as fh:
        c = client.post("/api/files", files={"file": ("later_2024_far.tif", fh, "image/tiff")}).json()
    off = client.post("/api/jobs", json={"tool": "forest", "inputs": {"a": a["id"], "b": c["id"]}, "params": {"mode": "ndvi"}}).json()
    assert off["state"] == "error" and "could not be lined up" in off["message"], off
