"""Mistakes in Satellite imagery found by examining it on real and made-up images (2 January 2027). Each test states the right answer, worked out here."""

from __future__ import annotations

import datetime as dt
import math
from pathlib import Path

import numpy as np
import pytest
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin

from terrax.local import TerraxError
from terrax.local import run as local_run
from terrax.processing.dates import date_from_filename
from terrax.processing.indices import index_def, reflectance_scale
from terrax.services import live

E0, N0 = 600000.0, 2850000.0
RED_NIR = {"red": 0, "nir": 1}


def _write(folder, name, data, nodata=None, dtype="float32", at=(E0, N0)):
    bands = np.asarray(data)[None] if np.ndim(data) == 2 else np.asarray(data)
    with rasterio.open(Path(folder) / name, "w", driver="GTiff", width=bands.shape[2], height=bands.shape[1], count=bands.shape[0], dtype=dtype, crs="EPSG:32646",
                       transform=from_origin(*at, 10, 10), nodata=nodata) as d:
        d.write(bands.astype(dtype))
    return str(Path(folder) / name)


def _stack(files, params, **k):
    return local_run("stack", {"files": files}, params, **k)


def _plot(size_m, at=(E0 + 100, N0 - 100)):
    """A square plot inside the image, as an analysis boundary."""
    to = Transformer.from_crs(32646, 4326, always_xy=True)
    (x, y), s = at, size_m
    ring = [list(to.transform(*p)) for p in ((x, y), (x + s, y), (x + s, y - s), (x, y - s), (x, y))]
    return {"name": "plot", "geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [ring]}}]}}


# --- 1. Dark pixels -----------------------------------------------------------------------------------------------------


def test_a_dark_pixel_does_not_ruin_the_mean_of_an_index(tmp_path):
    """Correction noise makes dark water slightly negative once the 2022 offset is taken off. NIR + red was then almost 0, and one real scene had a mean NDVI of 480 million."""
    red, nir = np.full((400, 400), 1400), np.full((400, 400), 4000)  # reflectance 0.04 and 0.30: NDVI 0.7647
    k = np.arange(1, 401)
    red[0], nir[0] = 1000 + k, 1000 - k  # cancel out, but for a rounding rest in about half of them
    red[1, 0], nir[1, 0] = 1010, 995
    ds = local_run("raster", {"file": _write(tmp_path, "s2.tif", [red, nir], dtype="uint16")},
                   {"view": {"mode": "index", "index": "ndvi", "bands": RED_NIR, "s2Offset": "added"}}).result["dataset"]
    n = 400 * 400
    assert ds["stats"]["mean"] == pytest.approx((0.26 / 0.34 * (n - 401) - 401) / n, abs=1e-4)  # the dark cells reflect red only: −1
    assert -1 <= ds["stats"]["min"] and ds["stats"]["max"] <= 1


@pytest.mark.parametrize("index", ["ndvi", "ndwi", "ndmi", "nbr", "ndbi"])
def test_a_normalised_difference_stays_between_minus_1_and_1(index):
    """Negative reflectance is noise around 0, so it counts as 0; where both bands are 0 there is nothing to compare, so there is no value."""
    d = index_def(index)
    a, b = np.array([-0.01, 0.2, -0.01, -0.3, 0.3, np.nan]), np.array([0.2, -0.01, -0.02, 0.3001, 0.1, 0.2])
    first = {"ndvi": "nir", "ndwi": "green", "ndmi": "nir", "nbr": "nir", "ndbi": "swir1"}[index]
    other = next(x for x in d.needs if x != first)
    got = d.compute({first: a, other: b})
    np.testing.assert_allclose(got, [-1, 1, np.nan, -1, 0.5, np.nan])


# --- 2. More than 255 images --------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def long_series(tmp_path_factory):
    """274 images, one every 9 days: column 0 falls at image 100, column 1 at image 256, column 2 at image 265; column 3 never."""
    folder, rng = tmp_path_factory.mktemp("long"), np.random.default_rng(1)
    days = [dt.date(2017, 1, 5) + dt.timedelta(9 * i) for i in range(274)]
    files = []
    for i, day in enumerate(days):
        y = 0.8 + 0.05 * math.cos(2 * math.pi * (day - days[0]).days / 365.25) + rng.normal(0, 0.005, (4, 4))
        y[:, :3] -= 0.4 * (i >= np.array([100, 256, 265]))
        files.append(_write(folder, f"n_{day}.tif", y))
    return days, files


@pytest.mark.parametrize("model", ["single", "seasonal"])
def test_losses_after_the_255th_image_keep_their_date(tmp_path, long_series, model):
    days, files = long_series
    r = _stack(files, {"mapBreaks": True, "breakModel": model}, out=tmp_path)
    b = r.result["breaks"]
    assert {x["date"]: x["pixels"] for x in b["byDate"]} == {days[k].isoformat(): 4 for k in (100, 256, 265)} and b["disturbedPixels"] == 12
    for name in ["disturbance_date.tif"] + (["disturbance_latest_date.tif"] if model == "seasonal" else []):
        with rasterio.open(next(tmp_path.rglob(name))) as f:
            a, colours = f.read(1), f.colormap(1)
        assert (a == [100, 256, 265, 1]).all() and colours[265][:3] != (0, 0, 0)


def test_the_map_tiles_of_a_long_series_show_its_last_dates(tmp_path, long_series):
    from types import SimpleNamespace

    from terrax.processing.maptiles import colour
    from terrax.processing.rio import Raster
    from terrax.tools.common import class_tiles

    _, files = long_series
    legend = {c["id"]: c["color"] for c in _stack(files, {"mapBreaks": True}).result["breaks"]["legend"]}
    classes = np.tile(np.array([100, 256, 265, 1], dtype=np.uint16), (4, 1))
    assert class_tiles(SimpleNamespace(dir=tmp_path, job_id="j"), "breaks", classes, [{"id": k, "color": v} for k, v in legend.items()], Raster(Path(files[0]), "n.tif"))
    with rasterio.open(tmp_path / "tiles_breaks.tif") as f:
        a = f.read()
    assert (a[0] == [100, 256, 265, 1]).all()
    shown = colour(a, {"kind": "classes", "palette": {str(k): v for k, v in legend.items()}})
    assert [list(c[:3]) for c in shown[0]] == [legend[k] for k in (100, 256, 265, 1)]


# --- 3. Bright Sentinel-2 images ----------------------------------------------------------------------------------------


def _bright(reflectance, form, seed=0):
    """An evenly bright image in one of the three number formats."""
    x = np.random.default_rng(seed).normal(reflectance, 0.01, (200, 200))
    return np.round({"added": x * 1e4 + 1000, "none": x * 1e4, "landsat": (x + 0.2) / 0.0000275}[form])


@pytest.mark.parametrize("form", ["added", "none"])
def test_a_bright_sentinel_2_image_is_not_taken_for_landsat(tmp_path, form):
    """Cloud or bright sand fills every band with numbers from 5,000 to 15,000. They were read as Landsat, and the setting was refused."""
    f = _write(tmp_path, "sand.tif", [_bright(0.80, form, 1), _bright(0.84, form, 2)], dtype="uint16")
    view = {"mode": "index", "index": "ndvi", "bands": RED_NIR}
    with pytest.raises(TerraxError, match=r"sand\.tif.*Landsat") as e:
        local_run("raster", {"file": f}, {"view": view})
    assert "Sentinel-2 numbers" in str(e.value)
    ds = local_run("raster", {"file": f}, {"view": view | {"s2Offset": form}}).result["dataset"]
    assert ds["stats"]["mean"] == pytest.approx(0.04 / 1.64, abs=0.001)


def test_a_dark_landsat_image_can_be_named_as_landsat(tmp_path):
    """Water or burnt ground in Landsat numbers looks the same as a bright Sentinel-2 image, so there the person must be able to say so."""
    f = _write(tmp_path, "burnt.tif", [_bright(0.06, "landsat", 1), _bright(0.10, "landsat", 2)], dtype="uint16")
    view = {"mode": "index", "index": "ndvi", "bands": RED_NIR, "s2Offset": "landsat"}
    res = local_run("raster", {"file": f}, {"view": view}).result
    assert res["dataset"]["stats"]["mean"] == pytest.approx(0.04 / 0.16, abs=0.005) and "Landsat Collection 2" in res["markdown"]


def test_the_other_bands_settle_what_the_index_bands_cannot(tmp_path):
    """Water by green and SWIR1 over dull ground: under 16,000 in both. The near-infrared band shows that the image is Landsat's; over cloud, a dark SWIR2 shows that it is not."""
    bands = {"green": 0, "nir": 1, "swir1": 2, "swir2": 3}
    view = {"mode": "index", "index": "ndbi", "bands": bands}
    dull = [_bright(v, "landsat", i) for i, v in enumerate((0.09, 0.30, 0.20, 0.15))]
    for index, want in (("ndwi", (0.09 - 0.30) / 0.39), ("ndbi", (0.20 - 0.30) / 0.50)):
        r = local_run("raster", {"file": _write(tmp_path, "l8.tif", dull, dtype="uint16")}, {"view": view | {"index": index}})
        assert r.result["dataset"]["stats"]["mean"] == pytest.approx(want, abs=0.005)
    cloud = [_bright(v, "none", i) for i, v in enumerate((0.85, 0.90, 0.60, 0.30))]
    with pytest.raises(TerraxError, match="1000 was added") as e:
        local_run("raster", {"file": _write(tmp_path, "cloud.tif", cloud, dtype="uint16")}, {"view": view})
    assert "Landsat" not in str(e.value)


def test_an_ordinary_landsat_image_is_still_recognised():
    scale, offset, _, kind = reflectance_scale([_bright(0.04, "landsat", 1), _bright(0.30, "landsat", 2)])
    assert (scale, offset, kind) == (pytest.approx(0.0000275), pytest.approx(-0.2), "landsat")


@pytest.mark.parametrize("said", ["added", "none"])
def test_numbers_that_can_only_be_landsat_are_not_read_as_sentinel_2(said):
    with pytest.raises(ValueError, match="Landsat"):
        reflectance_scale([_bright(0.04, "landsat", 1), _bright(0.30, "landsat", 2)], said=said)


def test_landsat_is_refused_for_reflectance_and_doubted_for_sentinel_2():
    with pytest.raises(ValueError, match="reflectance"):
        reflectance_scale([np.full((50, 50), 0.3)], said="landsat")
    _, offset, note, kind = reflectance_scale([np.full((50, 50), 1500.0)], said="landsat")
    assert (offset, kind) == (pytest.approx(-0.2), "landsat") and "check the setting" in note


def test_all_images_that_cannot_be_told_are_asked_about_together(tmp_path):
    dry = np.random.default_rng(0).normal(3000, 50, (2, 60, 60))
    files = [_write(tmp_path, "dry_2020-07-01.tif", dry, dtype="uint16"),
             _write(tmp_path, "sand_2021-07-01.tif", [_bright(0.80, "none", 1), _bright(0.84, "none", 2)], dtype="uint16")]
    with pytest.raises(TerraxError) as e:
        _stack(files, {"index": "ndvi", "bands": RED_NIR})
    assert "dry_2020-07-01.tif" in str(e.value) and "sand_2021-07-01.tif" in str(e.value)


# --- 4. NDVI stored as whole numbers ------------------------------------------------------------------------------------


def _slight(tmp_path, k, nodata=None, dtype="float32"):
    """Eight summers, 50 × 40 cells: 40 lose 0.4 from the fifth on, 1,000 lie 0.03 lower."""
    rng, files = np.random.default_rng(3), []
    for i in range(8):
        y = 0.8 + rng.normal(0, 0.003, (50, 40))
        if i >= 4:
            y[:1] -= 0.4
            y[1:26] -= 0.03
        files.append(_write(tmp_path, f"k{k}_{2016 + i}-07-01.tif", np.round(y * k) if k > 1 else y, nodata, dtype))
    return files


def test_ndvi_stored_times_10000_gives_the_same_map(tmp_path):
    """A drop of 0.03 was 300 in these files, far over the 0.15 asked for: 1,290 cells were disturbed instead of 40."""
    unit, whole = (_stack(f, {"index": "ndvi", "mapBreaks": True}) for f in (_slight(tmp_path, 1), _slight(tmp_path, 10000, dtype="int16")))
    assert unit.result["breaks"]["disturbedPixels"] == whole.result["breaks"]["disturbedPixels"] == 40
    for a, b in zip(unit.result["series"]["rows"], whole.result["series"]["rows"], strict=True):
        assert b["mean"] == pytest.approx(a["mean"], abs=1e-4)
    assert "divided by 10,000" in whole.markdown and "divided by 10,000" not in unit.markdown


def test_a_clouded_date_of_such_a_series_is_read_like_the_others(tmp_path):
    files = _slight(tmp_path, 10000, dtype="int16")
    _write(tmp_path, Path(files[2]).name, np.random.default_rng(4).integers(60, 200, (50, 40)), dtype="int16")  # NDVI 0.006 to 0.02
    means = [x["mean"] for x in _stack(files, {"index": "ndvi"}).result["series"]["rows"]]
    assert means[2] == pytest.approx(0.013, abs=0.001) and means[1] == pytest.approx(0.8, abs=0.01)


def test_values_that_are_no_index_in_any_known_form_are_not_mapped(tmp_path):
    """An NDVI image stretched to 0–255 cannot be turned back, so a smallest drop of 0.15 means nothing."""
    files = _slight(tmp_path, 250, dtype="uint8")
    assert "between −1 and 1" in _stack(files, {"index": "ndvi"}).markdown  # the trend is given, and the report says it
    with pytest.raises(TerraxError, match=r"k250_2016.*−1 and 1"):
        _stack(files, {"index": "ndvi", "mapBreaks": True})
    assert _stack(files, {"mapBreaks": True, "minDrop": 2}).result["breaks"]["label"] == "Band 1"  # no index named: the values are the person's own


# --- 5. Recovery --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("drop", [2018, 2021])
@pytest.mark.parametrize("years", [0.5, 1.0, 2.0, 5.0, 1e9])
def test_recovery_is_right_however_fast_the_forest_comes_back(years, drop):
    """The regained share is 1 − e^(−t/years) of the drop. Only the slope after the first, fastest regrowth was counted: 23 % where all of it was back."""
    from terrax.tools.raster.seasonal import fit_seasonal

    t = 2014 + np.arange(120) * 30.44 / 365.25
    after = t >= drop
    y = 0.8 + 0.05 * np.cos(2 * np.pi * t) - np.where(after, 0.4 * np.exp(-(t - drop) / years), 0)
    r = fit_seasonal(t, y[:, None] + np.random.default_rng(2).normal(0, 0.01, (120, 200)), 0.15)
    assert (r["count"] == 1).all()
    assert np.nanmedian(r["recovery"]) == pytest.approx(1 - math.exp(-(t[-1] - drop) / years), abs=0.05)


# --- 6. Dates in file names ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["NDVI_2019_250m.tif", "ndvi_2020_100m.tif", "NDVI_2019_030m_v2.tif", "ndvi-2019-250-m.tif", "S2_2019_10_30m.tif", "veg_2019_001km.tif", "NDVI_2019_250M.tif"])
def test_a_pixel_size_is_not_read_as_a_day(name):
    """250 m was read as day 250 of the year, 7 September."""
    assert date_from_filename(name) is None


@pytest.mark.parametrize(("name", "day"), [("MOD13Q1.A2019250.h25v06.tif", "2019-09-07"), ("ndvi_2024_075.tif", "2024-03-15"), ("NDVI_2019-07-15_250m.tif", "2019-07-15"),
                                           ("250m_2019250.tif", "2019-09-07"), ("S2_20240315T043701_10m.tif", "2024-03-15"), ("x_2024075_mean.tif", "2024-03-15"),
                                           ("LC09_20240315_30m.tif", "2024-03-15"), ("2024-03-15 10 m.tif", "2024-03-15"),
                                           ("cover_2020-01-01_pct.tif", "2020-01-01"), ("loss_20240315_ha.tif", "2024-03-15"), ("cover_2024_075_pct.tif", "2024-03-15"), ("2024-03-15_M1.tif", "2024-03-15")])
def test_dates_beside_a_pixel_size_are_still_read(name, day):
    assert date_from_filename(name) == dt.date.fromisoformat(day)


# --- 7. A missing mask band ---------------------------------------------------------------------------------------------


def _clouded(tmp_path, without=()):
    """Ground with NDVI 0.8 on every date, half of each image under cloud; band 3 holds the scene classes, except in the images `without`."""
    files = []
    for i in range(8):
        red, nir, scl = np.full((20, 20), 0.05), np.full((20, 20), 0.45), np.full((20, 20), 4.0)
        red[:10], nir[:10], scl[:10] = 0.6, 0.6, 9
        files.append(_write(tmp_path, f"q_{2016 + i}-07-01.tif", [red, nir] if i in without else [red, nir, scl]))
    return files


MASKED = {"index": "ndvi", "bands": RED_NIR, "qa": {"kind": "scl", "band": 2}}


def test_an_image_without_the_mask_band_stops_the_series(tmp_path):
    """Its clouds counted as ground, without a word: an "increasing" trend over ground that never changed."""
    ok = _stack(_clouded(tmp_path), MASKED).result["series"]
    assert [x["mean"] for x in ok["rows"]] == pytest.approx([0.8] * 8) and ok["trend"]["direction"] == "no trend"
    files = _clouded(tmp_path, without=(0, 2))
    for extra in ({}, {"mapBreaks": True}):
        with pytest.raises(TerraxError, match=r"band 3.*q_2016-07-01\.tif.*q_2018-07-01\.tif"):
            _stack(files, MASKED | extra)


def test_one_image_without_the_mask_band_is_refused(tmp_path):
    f = _clouded(tmp_path, without=(0,))[0]
    with pytest.raises(TerraxError, match=r"band 3.*q_2016-07-01\.tif"):
        local_run("raster", {"file": f}, {"view": {"mode": "index", "index": "ndvi", "bands": RED_NIR, "qa": {"kind": "scl", "band": 2}}})


def test_single_band_images_in_a_masked_series_are_named(tmp_path):
    """An NDVI image has no band to hold a mask; it may have been masked before it was saved, so it is used and the report says so."""
    files = [*_clouded(tmp_path)[:4], _write(tmp_path, "ndvi_2025-07-01.tif", np.full((20, 20), 0.8))]
    note = " ".join(_stack(files, MASKED).result["series"]["notes"])
    assert "ndvi_2025-07-01.tif" in note and "no cloud mask" in note


# --- 8 and 9. Median images ---------------------------------------------------------------------------------------------

GROUND = (0.03, 0.05, 0.04, 0.40)


def _median(tmp_path, scenes, bbox=None):
    """The median image of made-up scenes: (left edge in cells, width in cells, cloud mask or None) each, 100 rows of 10 m."""
    to = Transformer.from_crs(32646, 4326, always_xy=True)
    (w, s), (e, n) = to.transform(E0 + 10, N0 - 990), to.transform(E0 + 990, N0 - 10)  # a latitude–longitude box lies a little askew on the grid
    items = [live.StacItem.from_public({"id": f"S2_T{i}", "datetime": f"2024-07-{i + 1:02d}T00:00:00Z", "cloud": 10, "bbox": [0, 0, 1, 1], "assets": {}, "epsg": 32646}) for i in range(len(scenes))]

    def read(item, _box, path):
        left, width, cloud = scenes[int(item.id[-1])]
        cloud = np.zeros((100, width), dtype=bool) if cloud is None else cloud[:, :width]
        bands = [np.where(cloud, 0.6, g) for g in GROUND] + [np.where(cloud, 9, 4)]
        _write(Path(path).parent, Path(path).name, bands, np.nan, at=(E0 + left * 10, N0))
        return ["scene"]

    out = tmp_path / "median.tif"
    info = live.composite_s2(items, bbox or [w, s, e, n], out, tmp_path, read=read)
    with rasterio.open(out) as f:
        return f.read(), f.transform, info


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 0, 1), (1, 2, 0)])
def test_a_median_image_covers_what_any_of_its_scenes_covers(tmp_path, order):
    """It was cut to the first scene: 20 of 100 hectares, with "0.0 % of pixels" empty."""
    scenes = [(0, 100, None), (0, 100, None), (80, 20, None)]
    a, transform, info = _median(tmp_path, [scenes[i] for i in order])
    assert a.shape == (5, 100, 100) and (transform.c, transform.f) == (E0, N0) and info["emptyShare"] == 0
    np.testing.assert_allclose(a[2], 0.04, atol=1e-6)
    assert (a[4][:, :80] == 2).all() and (a[4][:, 80:] == 3).all()


def test_a_scene_of_the_next_utm_zone_fills_what_the_first_leaves(tmp_path):
    """On the line between two zones: the first scene ends after 40 of 100 cells, the others lie in zone 47 and reach over the whole area."""
    lon, lat = 96.0, 25.7
    area = [lon - 0.005, lat - 0.004, lon + 0.005, lat + 0.004]
    boxes = {z: live._utm_box(area, f"EPSG:326{z}") for z in (46, 47)}

    def read(item, _box, path):
        zone, share = (46, 0.4) if item.id == "a" else (47, 1.0)
        w, _, e, n = boxes[zone]
        bands = np.array([*GROUND, 4.0], dtype="float32")[:, None, None] * np.ones((1, 110, round((e - w) / 10 * share)), dtype="float32")
        with rasterio.open(path, "w", driver="GTiff", width=bands.shape[2], height=110, count=5, dtype="float32", crs=f"EPSG:326{zone}", transform=from_origin(w, n, 10, 10), nodata=np.nan) as d:
            d.write(bands)
        return ["scene"]

    items = [live.StacItem(id=k, datetime="2024-07-01T00:00:00Z", cloud=5.0, epsg=z, assets={}) for k, z in (("a", 32646), ("b", 32647), ("c", 32647))]
    info = live.composite_s2(items, area, tmp_path / "m.tif", tmp_path, read=read)
    with rasterio.open(tmp_path / "m.tif") as f:
        red, b = f.read(3), f.bounds
    w, _, e, n = boxes[46]
    assert abs(b.left - w) < 10 and abs(b.right - e) < 10 and abs(b.top - n) < 10
    assert np.isfinite(red).mean() > 0.97 and np.nanmax(np.abs(red - 0.04)) < 1e-6 and not any("area you chose" in x for x in info["notes"])


def test_what_no_scene_covers_is_reported(tmp_path):
    """Two scenes that end 30 cells short of the area asked for."""
    a, _, info = _median(tmp_path, [(0, 70, None), (0, 60, None)])
    assert np.isfinite(a[2]).sum() == 7000
    assert "over 70 % of the area you chose" in " ".join(info["notes"])


def test_scenes_that_cover_the_area_raise_no_such_note(tmp_path):
    _, _, info = _median(tmp_path, [(0, 100, None), (0, 100, None)])
    assert not any("area you chose" in n for n in info["notes"])


@pytest.mark.parametrize("shift", [0, 0.5])
def test_no_cloud_leaks_into_a_median_image(tmp_path, shift):
    """Half a cell apart, cloud was blended into its clear neighbours before it was masked: red 0.32 over ground of 0.04."""
    rng = np.random.default_rng(3)
    clouds = [(rng.random((10, 11)).repeat(10, 0).repeat(10, 1) < 0.4) for _ in range(5)]
    a, _, _ = _median(tmp_path, [(shift * (i % 2), 100, c) for i, c in enumerate(clouds)])
    seen = np.isfinite(a[2])
    assert seen.mean() > 0.9
    for band, g in zip(a, GROUND, strict=False):
        np.testing.assert_allclose(band[seen], g, atol=1e-4)


# --- 10. Small plots ----------------------------------------------------------------------------------------------------


@pytest.fixture
def growing(tmp_path):
    """Eight clear dates over 50 × 50 cells, NDVI rising 0.02 a year."""
    return [_write(tmp_path, f"g_{2014 + i}-07-01.tif", np.full((50, 50), 0.5 + 0.02 * i)) for i in range(8)]


def test_a_clear_plot_in_a_larger_image_has_a_trend(growing):
    """A plot of 1 ha in an image of 25 ha: every date was "4 % valid (excluded)"."""
    s = _stack(growing, {"boundary": _plot(100)}).result["series"]
    assert [x["validFraction"] for x in s["rows"]] == [1.0] * 8 and not any(x["sparse"] for x in s["rows"])
    assert s["trend"]["n"] == 8 and s["trend"]["senSlope"] == pytest.approx(0.02, abs=1e-4)


def test_a_clouded_plot_is_still_left_out(tmp_path):
    a = np.full((50, 50), 0.5)
    a[10:20, 10:19] = np.nan  # nine tenths of the plot
    files = [_write(tmp_path, f"c_{2014 + i}-07-01.tif", a if i == 3 else np.full((50, 50), 0.5)) for i in range(8)]
    rows = _stack(files, {"boundary": _plot(100)}).result["series"]["rows"]
    assert [x["sparse"] for x in rows] == [False, False, False, True, False, False, False, False] and rows[3]["validFraction"] == pytest.approx(0.1)


def test_shares_in_the_reports_are_those_of_the_plot(tmp_path, growing):
    f = _clouded(tmp_path)[0]  # cloud over rows 0–9
    view = {"mode": "index", "index": "ndvi", "bands": RED_NIR, "qa": {"kind": "scl", "band": 2}}
    r = local_run("raster", {"file": f}, {"view": view, "boundary": _plot(100, at=(E0 + 50, N0 - 50))})  # rows 5–14: half under cloud
    assert "removed 50.0 % of pixels" in r.markdown and "valid pixels 50 of 100 (50.0 %)" in r.markdown
    breaks = _stack(growing, {"mapBreaks": True, "boundary": _plot(100)}).result["breaks"]
    assert breaks["analysedPixels"] == 100 and any("; 0 pixels had fewer" in n for n in breaks["notes"])


# --- 11. Indices that rise where vegetation goes ------------------------------------------------------------------------


@pytest.mark.parametrize(("index", "rises"), [("ndbi", True), ("ndwi", True), ("ndvi", False), ("nbr", False)])
def test_the_report_says_when_a_drop_is_not_a_loss(tmp_path, index, rises):
    """These maps missed 96 % of real losses: NDBI and NDWI rise when trees go, and only drops are mapped."""
    bands = {"green": 0, "red": 1, "nir": 2, "swir1": 3, "swir2": 4}
    rng = np.random.default_rng(5)
    forest = (0.05, 0.03, 0.40, 0.15, 0.07)
    files = [_write(tmp_path, f"f_{2016 + i}-07-01.tif", [np.clip(rng.normal(v, 0.003, (10, 10)), 0.001, 1) for v in forest]) for i in range(8)]
    r = _stack(files, {"index": index, "bands": bands, "mapBreaks": True})
    b = r.result["breaks"]
    assert bool(b["caution"]) == rises and ("rises where vegetation is lost" in r.markdown) == rises
    if rises:
        assert "NDVI, NBR or NDMI" in b["caution"] and r.markdown.index(b["caution"]) < r.markdown.index("| Drop first seen |")


# --- 12. How far a large image was reduced ------------------------------------------------------------------------------


def test_the_report_gives_the_reduction_in_each_direction(tmp_path):
    from terrax.processing.rio import Raster
    from terrax.tools.raster.rasterset import dataset, raster_report

    r = Raster(Path(_write(tmp_path, "big.tif", np.random.default_rng(0).random((600, 600)))), "big.tif", max_pixels=40_000)
    assert (r.gw, r.gh) == (200, 200)
    assert "reduced 3× in each direction" in raster_report(dataset(r, {"mode": "band", "band": 0})[0])
