"""Patch polygons go to longitude and latitude in one step, with the coordinates each patch would get on its own."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from rasterio.crs import CRS
from rasterio.features import shapes
from rasterio.transform import from_origin
from rasterio.warp import transform_geom
from scipy import ndimage
from shapely.geometry import MultiPolygon, mapping, shape
from shapely.geometry.polygon import orient

from terrax.processing import patches
from terrax.processing.patches import label_patches, patches_to_geojson

# An older Indian datum given only by its shift to WGS 84, as in many local files.
EVEREST = "+proj=utm +zone=46 +ellps=evrst30 +towgs84=295,736,257,0,0,0,0 +units=m +no_defs"


def grid(crs, x, y, cell):
    c = CRS.from_user_input(crs)
    return SimpleNamespace(meta=SimpleNamespace(bbox=(0, 0, 1, 1), geographic=c.is_geographic), crs=c, transform=from_origin(x, y, cell, cell))


def one_by_one(labels, ids, raster):
    """The textbook way: every patch transformed on its own by GDAL, which also cuts a patch at the 180° line."""
    out = []
    for i in ids:
        g = mapping(MultiPolygon([shape(s) for s, _ in shapes((labels == i).astype(np.int32), mask=labels == i, connectivity=4, transform=raster.transform)]))
        g = shape(g if raster.meta.geographic else transform_geom(raster.crs, "EPSG:4326", g))
        polys = [orient(p, 1.0) for p in getattr(g, "geoms", [g])]
        out.append([[[[round(x, 7), round(y, 7)] for x, y in ring.coords] for ring in [p.exterior, *p.interiors]] for p in polys])
    return out


def features(labels, n, raster, **kw):
    area = np.bincount(labels.ravel(), minlength=n + 1).astype(float)
    return patches_to_geojson(labels, n, area, raster, lambda i, a: {"patch": i, "cells": a}, **kw)["fc"]["features"]


# A ring of cells with a hole, and three cells that touch only at their corners.
RING_AND_DIAGONAL = np.array([[1, 1, 1, 0, 0, 0], [1, 0, 1, 0, 1, 0], [1, 1, 1, 0, 0, 1], [0, 0, 0, 0, 1, 0]], dtype=bool)

RING_UTM = [
    [
        [[93.0, 25.7680748], [93.0, 25.7678039], [93.0002992, 25.7678039], [93.0002992, 25.7680748], [93.0, 25.7680748]],
        [[93.0000997, 25.7679845], [93.0001995, 25.7679845], [93.0001995, 25.7678942], [93.0000997, 25.7678942], [93.0000997, 25.7679845]],
    ],
]
DIAGONAL_UTM = [
    [
        [[93.0003989, 25.7679845], [93.0003989, 25.7678942], [93.0004986, 25.7678942], [93.0004986, 25.7679845], [93.0003989, 25.7679845]],
    ],
    [
        [[93.0004986, 25.7678942], [93.0004986, 25.7678039], [93.0005984, 25.7678039], [93.0005984, 25.7678942], [93.0004986, 25.7678942]],
    ],
    [
        [[93.0003989, 25.7678039], [93.0003989, 25.7677136], [93.0004986, 25.7677136], [93.0004986, 25.7678039], [93.0003989, 25.7678039]],
    ],
]


def test_hole_and_diagonal_cells_in_utm():
    labels, n = label_patches(RING_AND_DIAGONAL)
    ring, diagonal = features(labels, n, grid(32646, 500_000, 2_850_000, 10))
    # Saved from the one-by-one code this replaced.
    assert ring == {"type": "Feature", "properties": {"patch": 1, "cells": 8.0}, "geometry": {"type": "MultiPolygon", "coordinates": RING_UTM}}
    assert diagonal["properties"] == {"patch": 2, "cells": 3.0}
    assert diagonal["geometry"]["coordinates"] == DIAGONAL_UTM


def test_latitude_longitude_grid_is_left_as_it_is():
    labels, n = label_patches(RING_AND_DIAGONAL)
    ring = features(labels, n, grid(4326, 94, 26, 0.5))[0]["geometry"]["coordinates"]
    assert ring == [[[[94.0, 26.0], [94.0, 24.5], [95.5, 24.5], [95.5, 26.0], [94.0, 26.0]], [[94.5, 25.5], [95.0, 25.5], [95.0, 25.0], [94.5, 25.0], [94.5, 25.5]]]]


@pytest.mark.parametrize(("crs", "x", "y", "cell"), [
    (32646, 500_000, 2_850_000, 10),
    (EVEREST, 500_000, 2_850_000, 10),
    (27700, 400_000, 300_000, 25),
    (32760, 811_000, 8_020_000, 200),  # Fiji: the 180° line runs through it
    (3857, 20_030_000, -1_800_000, 200),  # Web Mercator past 180°
    (3413, -30_000, 30_000, 1_000),  # the North Pole is inside
    (3031, -30_000, 30_000, 1_000),  # and the South Pole
])
def test_every_patch_is_as_if_transformed_alone(crs, x, y, cell):
    m = ndimage.uniform_filter(np.random.default_rng(4).random((60, 60)), 3) < 0.45
    m[20:40, 5:55] = True  # one large patch across the middle
    labels, n = label_patches(m)
    raster = grid(crs, x, y, cell)
    got = features(labels, n, raster)
    assert len(got) == n > 20
    assert [f["geometry"]["coordinates"] for f in got] == one_by_one(labels, [f["properties"]["patch"] for f in got], raster)


def test_patch_across_the_180_degree_line_is_cut_there():
    m = np.zeros((40, 60), dtype=bool)
    m[10:30, 5:55] = True
    (f,) = features(m.astype(np.int32), 1, grid(32760, 810_000, 8_020_000, 200))
    parts = f["geometry"]["coordinates"]
    assert len(parts) == 2
    assert sorted(max(p[0] for p in part[0]) - min(p[0] for p in part[0]) < 1 for part in parts) == [True, True]


def test_the_grid_system_may_be_given_by_its_code():
    labels, n = label_patches(RING_AND_DIAGONAL)
    raster = grid(32646, 500_000, 2_850_000, 10)
    raster.crs = "EPSG:32646"  # as Residential plot gives it
    assert features(labels, n, raster)[0]["geometry"]["coordinates"] == RING_UTM


def test_one_transformer_serves_all_patches(monkeypatch):
    made = []
    real = patches.Transformer.from_crs
    monkeypatch.setattr(patches.Transformer, "from_crs", lambda *a, **k: made.append(1) or real(*a, **k))
    monkeypatch.setattr(patches, "transform_geom", lambda *a, **k: pytest.fail("a patch was transformed on its own"))
    labels, n = label_patches(np.random.default_rng(1).random((80, 80)) < 0.12)
    assert n > 300
    assert len(features(labels, n, grid(32646, 500_000, 2_850_000, 10))) == n
    assert len(made) == 1


def test_largest_patches_first_and_the_rest_counted():
    labels, n = label_patches(RING_AND_DIAGONAL)
    area = np.bincount(labels.ravel(), minlength=n + 1).astype(float)
    out = patches_to_geojson(labels, n, area, grid(32646, 500_000, 2_850_000, 10), lambda i, a: {"patch": i}, max_patches=1)
    assert [f["properties"]["patch"] for f in out["fc"]["features"]] == [1] and out["truncated"] == 1
