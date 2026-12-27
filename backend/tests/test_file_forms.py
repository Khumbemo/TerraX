"""The same scene saved in another form gives the same answer: rotated and bottom-up grids, Web Mercator, degrees and inches.

Expected values come from the scene as made here, from pyproj's geodesics, or from Chave et al. 2014 eq. 4 written out."""

from __future__ import annotations

import io
import math

import numpy as np
import pytest
import rasterio
from pyproj import Geod, Transformer
from rasterio.transform import Affine, from_origin

from tests.test_tools import run

N, CELL = 200, 30.0
CLEARING = (slice(50, 120), slice(60, 150))
E0, N0 = 500_000.0, 2_840_000.0  # UTM zone 46N, near Kohima
ROTATED = Affine.translation(E0, N0) * Affine.rotation(20) * Affine.scale(CELL, -CELL)
BOTTOM_UP = Affine(CELL, 0, E0, 0, CELL, N0 - N * CELL)
UPRIGHT = from_origin(E0, N0, CELL, CELL)


def tif(path, bands, crs, transform, dtype="float32", nodata=None):
    a = np.asarray(bands)
    a = a if a.ndim == 3 else a[None]
    with rasterio.open(path, "w", driver="GTiff", width=a.shape[2], height=a.shape[1], count=a.shape[0], dtype=dtype, crs=crs, transform=transform, nodata=nodata) as d:
        d.write(a.astype(dtype))
    return path


def upload(client, path):
    r = client.post("/api/files", files={"file": (path.name, path.read_bytes())})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def block_ha(crs, transform):
    """Geodesic area (ha) of the clearing, its edges cut into short pieces."""
    rows, cols = CLEARING
    t = np.linspace(0, 1, 50)
    c0, c1, r0, r1 = cols.start, cols.stop, rows.start, rows.stop
    p = [(c0 + (c1 - c0) * x, r0) for x in t] + [(c1, r0 + (r1 - r0) * x) for x in t] + [(c1 - (c1 - c0) * x, r1) for x in t] + [(c0, r1 - (r1 - r0) * x) for x in t]
    lon, lat = Transformer.from_crs(crs, 4326, always_xy=True).transform(*zip(*[transform * q for q in p], strict=True))
    return abs(Geod(ellps="WGS84").polygon_area_perimeter(lon, lat)[0]) / 1e4


def ndvi_pair():
    before, after = np.full((N, N), 0.8), np.full((N, N), 0.79)
    after[CLEARING] = 0.2
    return before, after


def forest_loss_ha(client, tmp_path, crs, transform):
    before, after = ndvi_pair()
    a = upload(client, tif(tmp_path / "ndvi_2016.tif", before, crs, transform))
    b = upload(client, tif(tmp_path / "ndvi_2024.tif", after, crs, transform))
    res = run(client, "forest", {"a": a, "b": b}, {"mode": "ndvi"})
    return sum(float(p["ha"]) for p in res["result"]["patchTable"]), res


@pytest.mark.parametrize("transform", [ROTATED, BOTTOM_UP], ids=["rotated", "bottom-up"])
def test_forest_loss_on_a_grid_that_is_not_north_up(client, tmp_path, transform):
    got, res = forest_loss_ha(client, tmp_path, "EPSG:32646", transform)
    assert got == pytest.approx(block_ha("EPSG:32646", transform), rel=0.01)
    (s, w), (n, e) = res["map"]["bounds"]
    assert s < n and w < e


@pytest.mark.parametrize("void", [None, -9999, -32768])
def test_slope_of_a_plane_on_a_rotated_grid(client, tmp_path, void):
    x, y = np.meshgrid(np.arange(N) + 0.5, np.arange(N) + 0.5)
    east, _ = ROTATED * (x, y)
    dem = 3000 - (east - E0) * math.tan(math.radians(10))
    if void is not None:
        dem[90:100, 90:100] = void  # not declared as no data
    res = run(client, "terrain", {"dem": upload(client, tif(tmp_path / "dem.tif", dem, "EPSG:32646", ROTATED))})
    t = res["terrain"]["slope"]
    assert t["mean"] == pytest.approx(10, abs=0.02) and t["max"] < 11  # a hole's code leaking into its edge would make a cliff
    assert res["terrain"]["aspectCounts"][2] == max(res["terrain"]["aspectCounts"])  # it falls to the east


def _stand(transform):
    """Crowns 14 m apart (heights 12-24 m) on bare ground, sampled at the cell centres of a 1 m grid."""
    rng = np.random.default_rng(4)
    x, y = (a.ravel() + rng.uniform(-1.5, 1.5, a.size) for a in np.meshgrid(np.arange(60, 240, 14), np.arange(60, 240, 14)))
    heights = rng.uniform(12, 24, x.size)
    j, i = np.meshgrid(np.arange(300) + 0.5, np.arange(300) + 0.5)
    east, north = transform * (j, i)
    chm = np.zeros(east.shape)
    for a, b, h in zip(x, y, heights, strict=True):
        r = (3.75 - 0.179 * h + 0.0124 * h * h) / 2
        d = np.hypot(east - E0 - a, north - N0 - b)
        chm = np.maximum(chm, np.where(d < r, h * (1 - 0.5 * (d / r) ** 2), 0))
    return chm, x.size


@pytest.mark.parametrize("split", [False, True], ids=["chm", "dsm-dtm"])
@pytest.mark.parametrize("degrees", [0, 20, 45])
def test_canopy_cover_and_trees_on_a_rotated_grid(client, tmp_path, degrees, split):
    """Interpolating a height raster spreads crown edges into the gaps: 7 % cover read as 10 %."""
    turned = Affine.translation(E0 + 150, N0 + 150) * Affine.rotation(degrees) * Affine.scale(1, -1) * Affine.translation(-150, -150)
    chm, trees = _stand(turned)
    if split:  # the same stand on a 35-degree slope
        j, i = np.meshgrid(np.arange(300) + 0.5, np.arange(300) + 0.5)
        ground = 1000 + (turned * (j, i))[0] * math.tan(math.radians(35)) - E0 * math.tan(math.radians(35))
        files = {"dsm": (chm + ground), "dtm": ground}
    else:
        files = {"chm": chm}
    ids = {k: upload(client, tif(tmp_path / f"{k}.tif", v, "EPSG:32646", turned)) for k, v in files.items()}
    c = run(client, "canopy", ids, {"threshold": 2, "minTree": 5})["canopy"]
    assert c["cover"] == pytest.approx((chm >= 2).mean(), rel=0.02)
    assert c["height"]["mean"] == pytest.approx(chm[chm >= 2].mean(), rel=0.02)
    assert c["trees"]["count"] == pytest.approx(trees, rel=0.02)


@pytest.mark.parametrize("degrees", [0, 20])
def test_an_undeclared_hole_in_a_canopy_raster_is_no_data(client, tmp_path, degrees):
    turned = Affine.translation(E0 + 150, N0 + 150) * Affine.rotation(degrees) * Affine.scale(1, -1) * Affine.translation(-150, -150)
    chm, _ = _stand(turned)
    share = (np.delete(chm, slice(100, 140), axis=0) >= 2).mean()
    chm[100:140] = -9999
    res = run(client, "canopy", {"chm": upload(client, tif(tmp_path / "chm.tif", chm, "EPSG:32646", turned))}, {"threshold": 2, "minTree": 5})
    assert res["canopy"]["cover"] == pytest.approx(share, rel=0.02)
    assert sum("contains -9999" in n for n in res["notes"]) == 1


@pytest.mark.parametrize("coarse", [False, True], ids=["same grid", "coarser ground"])
def test_undeclared_holes_in_surface_and_ground_models_are_no_data(client, tmp_path, coarse):
    chm, _ = _stand(upright := from_origin(E0, N0 + 300, 1, 1))
    share = (np.delete(chm, slice(100, 140), axis=0) >= 2).mean()
    dsm, dtm = chm + 900, np.full((150, 150) if coarse else (300, 300), 900.0)
    dsm[100:140] = -9999
    dtm[50:70] = -9999
    if not coarse:
        dtm[50:70], dtm[100:140] = 900, -9999
    ids = {"dsm": upload(client, tif(tmp_path / "dsm.tif", dsm, "EPSG:32646", upright)),
           "dtm": upload(client, tif(tmp_path / "dtm.tif", dtm, "EPSG:32646", from_origin(E0, N0 + 300, 2, 2) if coarse else upright))}
    res = run(client, "canopy", ids, {"threshold": 2, "minTree": 5})
    assert res["canopy"]["cover"] == pytest.approx(share, rel=0.02)
    assert res["canopy"]["height"]["max"] < 25 and sum("contains -9999" in n for n in res["notes"]) == 2


def test_a_rotated_ground_model_finer_or_coarser_than_the_surface_is_interpolated(client, tmp_path):
    """On a 35-degree slope, a copied 2 m ground model would be up to 0.7 m off under every crown."""
    turned = Affine.translation(E0 + 150, N0 + 150) * Affine.rotation(20) * Affine.scale(1, -1) * Affine.translation(-150, -150)
    chm, trees = _stand(turned)
    j, i = np.meshgrid(np.arange(300) + 0.5, np.arange(300) + 0.5)
    slope = math.tan(math.radians(35))
    dsm = chm + 1000 + ((turned * (j, i))[0] - E0) * slope
    coarse = turned * Affine.translation(-10, -10) * Affine.scale(2)
    j, i = np.meshgrid(np.arange(160) + 0.5, np.arange(160) + 0.5)
    dtm = 1000 + ((coarse * (j, i))[0] - E0) * slope
    ids = {"dsm": upload(client, tif(tmp_path / "dsm.tif", dsm, "EPSG:32646", turned)), "dtm": upload(client, tif(tmp_path / "dtm.tif", dtm, "EPSG:32646", coarse))}
    res = run(client, "canopy", ids, {"threshold": 2, "minTree": 5})
    assert res["canopy"]["cover"] == pytest.approx((chm >= 2).mean(), rel=0.02)
    assert res["canopy"]["trees"]["count"] == pytest.approx(trees, rel=0.02)
    turned_notes = [n for n in res["notes"] if "rotated grid" in n]
    assert len(turned_notes) == 2 and "copied" in turned_notes[0] and "interpolated" in turned_notes[1]


@pytest.mark.parametrize("dtype", ["uint8", "int16", "uint16", "float32"])
def test_the_corners_added_around_a_rotated_image_are_no_data(tmp_path, dtype):
    from terrax.processing.rio import Raster

    src = tif(tmp_path / "r.tif", np.full((2, N, N), 7), "EPSG:32646", ROTATED, dtype=dtype)
    before = src.read_bytes()
    r = Raster(src)
    (g,) = r.read_bands([1])
    share = float(np.isfinite(g.data).mean())
    assert share == pytest.approx(1 / (math.cos(math.radians(20)) + math.sin(math.radians(20))) ** 2, abs=0.01)
    assert np.unique(g.data[np.isfinite(g.data)]).tolist() == [7]
    assert r.meta.dtype == dtype and r.meta.nodata is None and r.meta.filename == "r.tif" and r.meta.bands == 2
    assert any("rotated" in w for w in r.meta.warnings)
    assert src.read_bytes() == before  # the upload itself is left alone


def test_the_turned_copy_is_kept_out_of_a_persons_own_folder(tmp_path):
    from terrax.processing.rio import Raster

    mine = tmp_path / "my data"
    mine.mkdir()
    src = tif(mine / "r.tif", np.ones((N, N)), "EPSG:32646", ROTATED)
    r = Raster(src)
    assert [p.name for p in mine.iterdir()] == ["r.tif"]
    assert r.path != src and np.isfinite(r.read_bands([0])[0].data).any()


def test_a_bottom_up_file_is_read_the_right_way_up(tmp_path):
    from terrax.processing.rio import Raster

    v = np.arange(N * N, dtype="float32").reshape(N, N)
    up = Raster(tif(tmp_path / "up.tif", v, "EPSG:32646", UPRIGHT))
    down = Raster(tif(tmp_path / "down.tif", v[::-1], "EPSG:32646", BOTTOM_UP))
    np.testing.assert_array_equal(up.read_bands([0])[0].data, down.read_bands([0])[0].data)
    assert down.meta.bbox == pytest.approx(up.meta.bbox) and down.meta.latlng_bounds == up.meta.latlng_bounds


@pytest.mark.parametrize("lat", [0.5, 25.7, 60.0])
def test_web_mercator_cells_are_measured_on_the_ellipsoid(tmp_path, lat):
    from terrax.processing.rio import Raster, ground_geometry

    x, y = Transformer.from_crs(4326, 3857, always_xy=True).transform(94.1, lat)
    r = Raster(tif(tmp_path / "wm.tif", np.ones((50, 50)), "EPSG:3857", from_origin(x, y, 30, 30)))
    g = ground_geometry(r.meta, 50, 50)
    back, geod = Transformer.from_crs(3857, 4326, always_xy=True), Geod(ellps="WGS84")
    lon0, lat0 = back.transform(x, y)
    lon1, lat1 = back.transform(x + 1500, y - 1500)
    area = abs(geod.polygon_area_perimeter([lon0, lon1, lon1, lon0], [lat0, lat0, lat1, lat1])[0])
    assert g.cell_area.sum() * 50 == pytest.approx(area, rel=2e-5)
    assert g.dy.sum() == pytest.approx(geod.inv(lon0, lat0, lon0, lat1)[2], rel=1e-6)
    assert g.dx[0] * 50 == pytest.approx(geod.inv(lon0, lat0, lon1, lat0)[2], rel=2e-5)


@pytest.mark.parametrize("crs", ["EPSG:4326", "EPSG:4979"])
def test_canopy_heights_on_a_degree_grid_are_metres(client, tmp_path, crs):
    chm = np.full((N, N), 0.2)
    chm[CLEARING] = 12
    f = upload(client, tif(tmp_path / "chm.tif", chm, crs, from_origin(94.1, 25.7, 1e-5, 1e-5)))
    res = run(client, "canopy", {"chm": f}, {"threshold": 2, "minTree": 5})
    cover = next(x for x in res["markdown"].splitlines() if x.startswith("| Canopy cover (≥ 2 m)"))
    assert float(cover.split("|")[2].split()[0]) == pytest.approx(70 * 90 / (N * N) * 100, abs=0.06)
    assert "Heights read as metres" in res["markdown"]


TREES = [(20, 15), (30, 20), (40, 25)]  # D (cm), H (m)
AGB = sum(0.0673 * (0.6 * d * d * h) ** 0.976 for d, h in TREES) / 1000 / 0.04  # t/ha on 400 m², ρ = 0.6


@pytest.mark.parametrize(
    ("head", "d_per_cm", "h_per_m"),
    [("dbh,height", 1, 1), ("DBH (cm),Height (m)", 1, 1), ("Diameter in cm,Height", 1, 1), ("DBH at 1.3 m (cm),Height", 1, 1), ("DBH at 1.3 m,Height", 1, 1),
     ("DBH (in),Height (m)", 1 / 2.54, 1), ("dbh_inches,height_ft", 1 / 2.54, 1 / 0.3048), ("DBH (mm),Height (feet)", 10, 1 / 0.3048), ("DBH (m),Height (m)", 0.01, 1), ("Girth (in),Height", math.pi / 2.54, 1)],
)
def test_inventory_units_come_from_the_column_titles(client, head, d_per_cm, h_per_m):
    csv = f"plot,species,{head}\n" + "".join(f"1,x,{d * d_per_cm:.6f},{h * h_per_m:.6f}\n" for d, h in TREES)
    f = client.post("/api/files", files={"file": ("trees.csv", io.BytesIO(csv.encode()))}).json()["id"]
    res = run(client, "carbon", {"file": f}, {"plotAreaM2": 400, "defaultDensity": 0.6})
    line = next(x for x in res["markdown"].splitlines() if x.startswith("|") and "bove-ground" in x)
    assert float(line.split("|")[2].split()[0]) == pytest.approx(AGB, rel=2e-3)
    plain = ("dbh,height", "DBH (cm),Height (m)", "Diameter in cm,Height", "DBH at 1.3 m (cm),Height", "DBH at 1.3 m,Height")
    assert ("converted to" in res["markdown"]) == (head not in plain)


@pytest.mark.parametrize(("title", "size"), [("Area_m2", 400), ("Area (ha)", 0.04), ("Plot_area_acres", 400 / 4046.8564224)])
def test_plot_sizes_in_hectares_and_acres(client, title, size):
    csv = f"plot,{title},species,dbh,height\n" + "".join(f"1,{size:.8f},x,{d},{h}\n" for d, h in TREES)
    f = client.post("/api/files", files={"file": ("trees.csv", io.BytesIO(csv.encode()))}).json()["id"]
    res = run(client, "carbon", {"file": f}, {"defaultDensity": 0.6})
    line = next(x for x in res["markdown"].splitlines() if x.startswith("|") and "bove-ground" in x)
    assert float(line.split("|")[2].split()[0]) == pytest.approx(AGB, rel=2e-3)
