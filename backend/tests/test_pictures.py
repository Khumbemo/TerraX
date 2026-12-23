"""Result pictures: saved without any change to a pixel, and made side by side where a tool has several."""

from __future__ import annotations

import threading

import numpy as np
from PIL import Image

from terrax.processing import render
from terrax.tools import context
from tests.test_tools import run, sample


def test_a_saved_picture_is_unchanged(tmp_path):
    rgba = np.random.default_rng(1).integers(0, 256, (300, 200, 4), "uint8")
    assert np.array_equal(np.array(Image.open(render.save_png(rgba, tmp_path / "a.png"))), rgba)


def test_terrain_pictures_are_made_side_by_side(client, monkeypatch):
    monkeypatch.setenv("TERRAX_TILE_THREADS", "3")
    together = threading.Barrier(3, timeout=20)  # opens only when all three are being saved at once
    real = render.save_png
    monkeypatch.setattr(context, "save_png", lambda rgba, path: (together.wait(), real(rgba, path))[1])
    layers = run(client, "terrain", {"dem": sample(client, "terrain_dem_synthetic.tif")})["layers"]
    assert all(client.get(layers[v]).headers["content-type"] == "image/png" for v in ("hillshade", "slope", "elevation"))


def test_a_picture_that_fails_fails_the_job(client, monkeypatch):
    def full(*_a):
        raise OSError("No space left on device")

    monkeypatch.setattr(context, "save_png", full)
    job = client.post("/api/jobs", json={"tool": "terrain", "inputs": {"dem": sample(client, "terrain_dem_synthetic.tif")}, "params": {}}).json()
    assert job["state"] == "error"
