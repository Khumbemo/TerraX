"""Residential plot: two dates with nothing changed between them, and drone images that carry a transparency band."""

from __future__ import annotations

import io

import numpy as np
import pytest
import rasterio
from PIL import Image
from pyproj import Transformer
from rasterio.transform import from_origin
from scipy.ndimage import gaussian_filter

from tests.test_tools import run

E0, N0, CELL = 410_000.0, 2_840_000.0, 0.2  # a 40 × 30 m plot in UTM zone 46N
SHED = (slice(215, 240), slice(210, 235))  # 25 m², new in the later image, well inside
HOUSE = (slice(165, 210), slice(275, 330))


def plot():
    corners = [(E0, N0), (E0 + 40, N0), (E0 + 40, N0 + 30), (E0, N0 + 30), (E0, N0)]
    tr = Transformer.from_crs(32646, 4326, always_xy=True)
    ring = [list(tr.transform(*p)) for p in corners]
    return {"name": "Plot", "areaM2": 1200, "geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [ring]}}]}}


def scene(year, shed, smooth=0):
    """Red, green and blue of a lawn with a red house, 0–255; `smooth` makes the lawn patchy, as real ground is, instead of pixel noise."""
    ground = np.random.default_rng(1).normal(0, 1, (450, 500))
    if smooth:
        ground = gaussian_filter(ground, smooth)
    ground *= 8 / ground.std()
    a = np.stack([80 + ground, 120 + ground, 60 + ground])
    a[:, HOUSE[0], HOUSE[1]] = np.array([190, 70, 60])[:, None, None]
    if shed:
        a[:, SHED[0], SHED[1]] = 190
    return np.clip(a + np.random.default_rng(year).normal(0, 0.8, a.shape), 1, 254)


def image(client, tmp_path, year, shed=False, alpha=None):
    a = scene(year, shed)
    if alpha is not None:
        a = np.concatenate([np.where(alpha, a, 0), np.where(alpha, 255, 0)[None]])
    p = tmp_path / f"plot_{year}.tif"
    with rasterio.open(p, "w", driver="GTiff", width=500, height=450, count=len(a), dtype="uint8", crs="EPSG:32646", transform=from_origin(E0 - 30, N0 + 60, CELL, CELL)) as d:
        d.write(a.astype("uint8"))
        if alpha is not None:
            d.colorinterp = [rasterio.enums.ColorInterp[n] for n in ("red", "green", "blue", "alpha")]
    f = client.post("/api/files", files={"file": (p.name, p.read_bytes())}).json()["id"]
    return {"file": f, "label": f"Plot {year}", "date": f"{year}-02-01"}


def test_nothing_changed_is_a_result(client, tmp_path):
    images = [image(client, tmp_path, 2019), image(client, tmp_path, 2024)]
    res = run(client, "residential", {}, {"mode": "geo", "images": images, "boundary": plot()})
    assert res["comparison"]["patches"] == [] and res["comparison"]["changedInside"] == 0 and res["downloads"] == []
    assert "No changed patch crosses the boundary" in res["markdown"]


@pytest.mark.parametrize("both", [True, False], ids=["both with transparency", "only the later one"])
def test_drone_images_with_a_transparency_band(client, tmp_path, both):
    clear = np.ones((450, 500), bool)
    clear[:, :40] = False  # an empty margin, stored as black
    images = [image(client, tmp_path, 2019, alpha=clear if both else None), image(client, tmp_path, 2024, shed=True, alpha=clear)]
    res = run(client, "residential", {}, {"mode": "geo", "images": images, "boundary": plot(), "bufferM": 28})
    assert [round(p["area"]) for p in res["comparison"]["patches"]] == [25]
    im = np.asarray(Image.open(io.BytesIO(client.get(res["views"]["now"]).content)).convert("RGB"))
    red, _, blue = im[im.shape[0] * 190 // 450, im.shape[1] * 300 // 500]
    assert red > 2 * blue  # the red roof is red


def jpg(client, year, shed, quality, colour_detail):
    b = io.BytesIO()
    Image.fromarray(scene(year, shed, 2).astype("uint8").transpose(1, 2, 0)).save(b, "JPEG", quality=quality, subsampling=colour_detail)
    f = client.post("/api/files", files={"file": (f"plot_{year}.jpg", b.getvalue())}).json()["id"]
    return {"file": f, "label": f"Plot {year}", "date": f"{year}-02-01"}


@pytest.mark.parametrize(("quality", "colour_detail"), [(95, 0), (92, 2), (75, 2)])
def test_jpg_photos_measure_the_change_not_its_blurred_edge(client, quality, colour_detail):
    images = [jpg(client, 2019, False, quality, colour_detail), jpg(client, 2024, True, quality, colour_detail)]
    res = run(client, "residential", {}, {"mode": "photo", "images": images, "outline": [[150, 300], [350, 300], [350, 150], [150, 150]], "groundWidthM": 100})
    (p,) = res["comparison"]["patches"]
    assert p["area"] == pytest.approx(25, abs=1)
    assert "JPG" in res["markdown"]


def test_a_geotiff_compressed_as_jpg(client, tmp_path):
    images = []
    for year, shed in ((2019, False), (2024, True)):
        p = tmp_path / f"ortho_{year}.tif"
        with rasterio.open(p, "w", driver="GTiff", width=500, height=450, count=3, dtype="uint8", crs="EPSG:32646", transform=from_origin(E0 - 30, N0 + 60, CELL, CELL),
                           compress="JPEG", photometric="YCBCR", tiled=True, blockxsize=256, blockysize=256, JPEG_QUALITY=75) as d:
            d.write(scene(year, shed, 2).astype("uint8"))
        f = client.post("/api/files", files={"file": (p.name, p.read_bytes())}).json()["id"]
        images.append({"file": f, "label": str(year), "date": f"{year}-02-01"})
    res = run(client, "residential", {}, {"mode": "geo", "images": images, "boundary": plot()})
    (p,) = res["comparison"]["patches"]
    assert p["area"] == pytest.approx(25, abs=1)
    assert "JPG" in res["markdown"]


def test_uncompressed_images_are_measured_as_before(client, tmp_path):
    images = [image(client, tmp_path, 2019), image(client, tmp_path, 2024, shed=True)]
    res = run(client, "residential", {}, {"mode": "geo", "images": images, "boundary": plot()})
    assert [round(p["area"], 1) for p in res["comparison"]["patches"]] == [25.0]
    assert "JPG" not in res["markdown"]
