"""Mistakes in Forest loss found by examining it on real and made-up scenes (1 January 2027). Each test states the right answer, worked out here."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from terrax.local import TOOLS, TerraxError
from terrax.local import run as local_run
from terrax.processing.emissions import estimate
from terrax.processing.indices import reflectance_scale

TREES, CLEARED = 0.8, 0.25
E0, N0 = 603000.0, 2846000.0


def _write(folder, name, data, res=30.0, nodata=None, dtype="float32", crs="EPSG:32646", at=(E0, N0)):
    bands = np.asarray(data)[None] if np.ndim(data) == 2 else np.asarray(data)
    with rasterio.open(folder / name, "w", driver="GTiff", width=bands.shape[2], height=bands.shape[1], count=bands.shape[0], dtype=dtype, crs=crs,
                       transform=from_origin(*at, res, res), nodata=nodata) as d:
        d.write(bands.astype(dtype))
    return str(folder / name)


def _forest(inputs, params, **k):
    return local_run("forest", inputs, params, **k)


def _result(inputs, params):
    return _forest(inputs, params).result["result"]


def _notes(r):
    return " ".join(r["notes"])


@pytest.fixture
def pair(tmp_path):
    """60 × 60 cells of forest at 30 m; 400 of them, in the middle, are cleared."""
    before = np.full((60, 60), TREES)
    after = before.copy()
    after[20:40, 20:40] = CLEARED
    return {"a": _write(tmp_path, "n_2020-06-01.tif", before), "b": _write(tmp_path, "n_2021-06-01.tif", after)}


# --- Hansen layers ------------------------------------------------------------------------------------------------------


def _hansen(tmp_path, cover=45, year=12, **k):
    years = np.zeros((40, 50))
    years[5:15, 5:25] = year
    return _write(tmp_path, "lossyear.tif", years, dtype="uint8", **k), _write(tmp_path, "treecover2000.tif", np.full((40, 50), cover), dtype="uint8")


def test_the_listed_inputs_name_the_hansen_layers_in_the_order_the_tool_reads_them(tmp_path):
    slots = TOOLS["forest"]["inputs"]
    assert "lossyear" in slots["a"] and "treecover2000" not in slots["a"]
    assert "treecover2000" in slots["b"] and "lossyear" not in slots["b"]
    years, cover = _hansen(tmp_path)
    r = _result({"a": years, "b": cover}, {"mode": "hansen"})
    assert (r["totalLoss"]["pixels"], r["baseline"]["pixels"]) == (200, 2000)


@pytest.mark.parametrize("cover", [45, 12])
def test_hansen_layers_in_the_wrong_order_are_refused(tmp_path, cover):
    """Swapped, 45 % cover was read as the year 2045 and the report said that nothing was lost. 12 % looks like the year 2012, so there the names tell."""
    years, trees = _hansen(tmp_path, cover=cover)
    with pytest.raises(TerraxError, match=r"lossyear.*first|order"):
        _forest({"a": trees, "b": years}, {"mode": "hansen", "canopyThreshold": 10})


def test_a_loss_year_that_has_not_happened_yet_is_refused_wherever_it_is(tmp_path):
    years = np.zeros((40, 50))
    years[3, 7] = 45  # one cell
    with pytest.raises(TerraxError, match="lossyear"):
        _forest({"a": _write(tmp_path, "years.tif", years, dtype="uint8")}, {"mode": "hansen"})


def test_zero_declared_as_no_data_in_lossyear_still_means_no_loss(tmp_path):
    """Exports often declare 0 as no data. In lossyear 0 is "no loss", so the forest that was not lost disappeared and 100 % was reported lost."""
    years, cover = _hansen(tmp_path, nodata=0)
    r = _result({"a": years, "b": cover}, {"mode": "hansen"})
    assert (r["totalLoss"]["pixels"], r["baseline"]["pixels"]) == (200, 2000) and "0 means no loss" in _notes(r)


@pytest.mark.parametrize("code", [200, 255])
def test_a_code_that_is_no_tree_cover_is_not_forest_in_2000(tmp_path, code):
    years, _ = _hansen(tmp_path)
    cover = np.full((40, 50), 45)
    cover[20:] = code  # a lake, or a gap
    r = _result({"a": years, "b": _write(tmp_path, "treecover2000_lake.tif", cover, dtype="uint8")}, {"mode": "hansen"})
    assert (r["totalLoss"]["pixels"], r["baseline"]["pixels"]) == (200, 1000) and "no tree cover" in _notes(r)


# --- Loss by step -------------------------------------------------------------------------------------------------------


def test_loss_hidden_by_cloud_is_not_dated_to_the_next_step_as_if_it_had_been_seen(tmp_path):
    """Cleared while the 2021 image was cloudy on the western half: the 2022 image shows it first, but the loss can be from 2021."""
    trees, cut, cloud = np.full((50, 50), TREES), np.full((50, 50), TREES), np.full((50, 50), TREES)
    cut[10:30, 10:30] = CLEARED
    cloud[:, :25] = np.nan
    files = {"a": _write(tmp_path, "n_2020-06-01.tif", trees), "between": [_write(tmp_path, "n_2021-06-01.tif", cloud)], "b": _write(tmp_path, "n_2022-06-01.tif", cut)}
    got = _forest(files, {"mode": "ndvi"})
    first, second = got.result["result"]["lossBySteps"]
    assert (first["pixels"], second["pixels"]) == (0, 400)
    assert (first["maybeEarlier"]["pixels"], second["maybeEarlier"]["pixels"]) == (0, 15 * 20)
    assert first["forestSeen"] == pytest.approx(0.5) and second["forestSeen"] == pytest.approx(1)
    assert "may have been lost in an earlier step" in got.markdown
    (row,) = [x for x in got.markdown.splitlines() if x.startswith("| n_2020-06-01.tif | n_2021-06-01.tif |")]
    assert "50.0 %" in row


def test_a_series_without_cloud_has_no_warning_about_earlier_loss(tmp_path, pair):
    got = _forest(pair | {"between": [_write(tmp_path, "n_2020-09-01.tif", np.full((60, 60), TREES))]}, {"mode": "ndvi"})
    assert [s["maybeEarlier"]["pixels"] for s in got.result["result"]["lossBySteps"]] == [0, 0]
    assert "may have been lost in an earlier step" not in got.markdown


# --- Maps of the forest at the start and of biomass -----------------------------------------------------------------------


COVER = {"mode": "ndvi", "forestMap": {"kind": "cover", "minCover": 10, "minHa": 0}}


def _with_map(tmp_path, pair, data, spec=COVER, **k):
    return _result(pair | {"forestMap": _write(tmp_path, "map.tif", data, **k)}, spec)


def test_percent_cover_of_nearly_treeless_land_is_not_read_as_a_fraction(tmp_path, pair):
    """1 % everywhere but 20 cells of 60 %: fewer than one cell in a hundred is above 1, and the 1 % was read as 100 %."""
    cover = np.ones((60, 60))
    cover[30, :20] = 60
    r = _with_map(tmp_path, pair, cover, dtype="uint8")
    assert r["forestBefore"]["pixels"] == 20


def test_cover_given_as_a_fraction_is_still_read_as_one(tmp_path, pair):
    cover = np.full((60, 60), 0.05)
    cover[:30] = 0.65
    r = _with_map(tmp_path, pair, cover)
    assert r["forestBefore"]["pixels"] == 30 * 60 and "fraction" in _notes(r)


def test_a_cover_map_of_only_zeros_and_ones_is_not_guessed(tmp_path, pair):
    """1 can be 1 % or "forest". Read as a class map, it is clear."""
    mask = np.zeros((60, 60))
    mask[:30] = 1
    with pytest.raises(TerraxError, match="only 0 and 1"):
        _with_map(tmp_path, pair, mask, dtype="uint8")
    r = _with_map(tmp_path, pair, mask, {"mode": "ndvi", "forestMap": {"kind": "classes", "classes": [1], "minHa": 0}}, dtype="uint8")
    assert r["forestBefore"]["pixels"] == 30 * 60


@pytest.mark.parametrize("gap", [-9999, 200, 253])
def test_codes_that_are_no_tree_cover_are_left_out(tmp_path, pair, gap):
    """A gap marked −9999 without saying so, and MODIS MOD44B's 200 (water) and 253 (fill), which counted as dense forest."""
    cover = np.full((60, 60), 70)
    cover[:, 45:] = gap
    r = _with_map(tmp_path, pair, cover, dtype="int16")
    assert (r["validPixels"], r["forestBefore"]["pixels"]) == (45 * 60, 45 * 60) and f"{gap:g}".replace("-", "−") in _notes(r).replace("-", "−")


def test_codes_do_not_leak_into_the_cells_beside_them(tmp_path, pair):
    """A 10 m map on the 30 m image: each image cell on the edge averages 9 map cells, 3 of them a gap."""
    cover = np.full((180, 180), 70)
    cover[:, 91:] = -9999  # cell column 30 holds one map column with data and two without
    r = _with_map(tmp_path, pair, cover, res=10.0, dtype="int16")
    assert r["forestBefore"]["pixels"] == 31 * 60


def test_numbers_that_are_not_percent_are_refused_as_tree_cover(tmp_path, pair):
    with pytest.raises(TerraxError, match="0 to 100"):
        _with_map(tmp_path, pair, np.random.default_rng(1).integers(0, 250, (60, 60)), dtype="uint8")


def test_an_unmarked_gap_in_a_height_or_class_map_is_not_treeless_land(tmp_path, pair):
    for name, value, spec in (("height", 20, {"kind": "height", "minHa": 0}), ("classes", 10, {"kind": "classes", "classes": [10], "minHa": 0})):
        data = np.full((60, 60), value)
        data[:, 45:] = -9999
        assert _with_map(tmp_path, pair, data, {"mode": "ndvi", "forestMap": spec}, dtype="int16")["validPixels"] == 45 * 60, name


@pytest.mark.parametrize("res", [30.0, 3.0])
@pytest.mark.parametrize(("gap", "dtype"), [(-9999, "float32"), (65535, "uint16")])
def test_an_unmarked_gap_in_a_biomass_map_does_not_change_the_biomass(tmp_path, pair, res, gap, dtype):
    k = round(30 / res)
    agb = np.full((60 * k, 60 * k), 150)
    agb[:, 31 * k + k // 2:] = gap  # the gap's edge runs through the cleared cells
    if k > 1:
        agb[::k, ::k] = gap  # and one fine cell in a hundred is missing in every image cell: −9999 there lowered 150 t/ha to 48
    e = _forest(pair | {"biomass": _write(tmp_path, "agb.tif", agb, res=res, dtype=dtype)}, {"mode": "ndvi"}).result["emissions"]
    assert e["agb"] == pytest.approx(150) and 0.5 < e["biomassMap"]["coveredShare"] < 0.65


# --- Shares, intervals and what the report must say ------------------------------------------------------------------------


def test_shares_are_of_area_not_of_cells(tmp_path):
    """8 degrees of latitude: a cell in the south is larger than one in the north, so a quarter of the cells is not a quarter of the land."""
    n = 200
    south = np.zeros((n, n), dtype=bool)
    south[150:] = True
    lat = np.radians(60 - (np.arange(n) + 0.5) * 0.04)
    right = np.cos(lat)[150:].sum() / np.cos(lat).sum() * 100  # 27 %, on a sphere
    k = {"res": 0.04, "crs": "EPSG:4326", "at": (20, 60)}
    files = {"a": _write(tmp_path, "ly.tif", np.where(south, 3, 0), dtype="uint8", **k), "b": _write(tmp_path, "tc.tif", np.full((n, n), 80), dtype="uint8", **k)}

    def percent(markdown, start):
        (row,) = [x for x in markdown.splitlines() if x.startswith(start)]
        return float(row.split("|")[-2].replace("%", ""))

    assert percent(_forest(files, {"mode": "hansen"}).markdown, "| Loss as share") == pytest.approx(right, abs=0.03)
    before, after = np.full((n, n), TREES), np.where(south, CLEARED, TREES)
    files = {"a": _write(tmp_path, "n_2020.tif", before, **k), "b": _write(tmp_path, "n_2021.tif", after, **k)}
    assert percent(_forest(files, {"mode": "ndvi"}).markdown, "| Loss as share") == pytest.approx(right, abs=0.03)
    high = next(x for x in _forest(files, {"mode": "burn"}).markdown.splitlines() if x.startswith("| Moderate-high"))  # a fall of 0.55
    assert percent(high, "|") == pytest.approx(right, abs=0.03)


def test_biomass_left_after_clearing_widens_the_relative_error():
    """E is proportional to B − B_after: with 310 t/ha ± 20 % and 200 left, 110 ± 62, so ± 56 %."""
    e = estimate(100, None, 250, 50, after_biomass=200)
    assert e["uncertaintyPct"]["approach1"] == pytest.approx(0.2 * 310 / 110 * 100)
    assert (e["co2High"] - e["co2Low"]) / 2 / e["co2"] * 100 == pytest.approx(0.2 * 310 / 110 * 100, rel=0.05)
    with_area = estimate(100, 10, 250, 50, after_biomass=200)
    assert with_area["uncertaintyPct"]["approach1"] == pytest.approx(math.hypot(10, 0.2 * 310 / 110 * 100))
    assert estimate(100, None, 250, 50, after_biomass=310)["uncertaintyPct"]["approach1"] == 0  # nothing emitted


def test_the_burn_report_says_that_other_damage_counts_too(tmp_path, pair):
    assert "clear-cuts" in _forest(pair, {"mode": "burn"}).markdown


def test_the_loss_report_says_how_much_is_missed(tmp_path, pair):
    md = _forest(pair, {"mode": "ndvi"}).markdown
    assert "misses" in md and "regrow" in md


def test_the_report_says_when_the_polygon_file_leaves_patches_out(tmp_path):
    before = np.full((160, 160), TREES)
    after = before.copy()
    after[::2, ::2] = CLEARED  # 6,400 patches of one cell
    files = {"a": _write(tmp_path, "n_2020.tif", before), "b": _write(tmp_path, "n_2021.tif", after)}
    got = _forest(files, {"mode": "ndvi"}, out=str(tmp_path / "out"))
    (polygons,) = (tmp_path / "out").glob("*.geojson")
    assert len(json.loads(polygons.read_text())["features"]) == 5000
    assert "5,000 largest of 6,400" in got.markdown
    assert "largest of" not in _forest({"a": files["a"], "b": files["a"]} | {"b": _write(tmp_path, "n_2022.tif", np.where(np.arange(160) < 9, CLEARED, before))}, {"mode": "ndvi"}).markdown


# --- The Sentinel-2 numbers of an image without vegetation ---------------------------------------------------------------


def _ground(added, water=0.0, shape=(500, 500)):
    """Dry ground whose darkest places reflect 0.10 to 0.12 (× 10,000), with `water` of it under water."""
    rng = np.random.default_rng(4)
    nir, swir = rng.normal(2300, 350, shape).clip(1020, None), rng.normal(2100, 330, shape).clip(1020, None)
    wet = np.zeros(shape, dtype=bool)
    wet[: round(shape[0] * water)] = True
    return [np.where(wet, rng.uniform(20, 150, shape), b) + added for b in (nir, swir)]


def test_dark_ground_is_not_taken_for_water_with_1000_added():
    """The darkest 0.1 % lies between 1000 and 1200 here because the ground is dark, not because 1000 was added."""
    assert reflectance_scale(_ground(0))[3] == "s2-unknown"


def test_water_still_tells_that_1000_was_added():
    assert reflectance_scale(_ground(1000, water=0.05))[3] == "s2-offset"
    assert reflectance_scale(_ground(0, water=0.05))[3] == "s2"


def test_a_small_image_is_asked_about_even_with_dark_places():
    """On real scenes the dark places of images of 100 × 100 cells misled the rule; from 400 × 400 cells they did not."""
    assert reflectance_scale(_ground(1000, water=0.3, shape=(100, 100)))[3] == "s2-unknown"


# --- Found when the fixes themselves were checked ------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["treecover_loss_year.tif", "gfc_treecover2000_lossyear.tif"])
def test_a_loss_year_file_is_not_refused_for_its_name(tmp_path, name):
    _, cover = _hansen(tmp_path)
    (tmp_path / "lossyear.tif").rename(tmp_path / name)
    assert _result({"a": str(tmp_path / name), "b": cover}, {"mode": "hansen"})["totalLoss"]["pixels"] == 200


@pytest.mark.parametrize(("here", "dtype"), [(1, "uint8"), (0.6, "float32")])
def test_percent_is_recognised_from_the_rest_of_the_map(tmp_path, pair, here, dtype):
    """A large percent map, of which the image covers only nearly treeless land: 1 or 0.6 there is percent, as the 70 elsewhere shows."""
    cover = np.full((60, 300), 70.0)
    cover[:, :80] = here
    r = _with_map(tmp_path, pair, cover, dtype=dtype)
    assert r["forestBefore"]["pixels"] == 0 and r["validPixels"] == 3600


def test_a_map_that_lies_elsewhere_is_still_reported(tmp_path, pair):
    with pytest.raises(TerraxError, match="does not overlap"):
        _with_map(tmp_path, pair, np.full((60, 60), 70), at=(E0 + 90_000, N0))


def test_the_maps_can_be_in_another_coordinate_system(tmp_path, pair):
    """Cover and biomass in degrees, with undeclared gaps outside the cleared place."""
    from pyproj import Transformer

    lon, lat = Transformer.from_crs(32646, 4326, always_xy=True).transform(E0, N0)
    k = {"res": 0.0001, "crs": "EPSG:4326", "at": (lon - 0.001, lat + 0.001)}
    cover, agb = np.full((220, 220), 70), np.full((220, 220), 150)
    cover[:30], agb[:30] = -9999, -9999
    files = pair | {"forestMap": _write(tmp_path, "c.tif", cover, dtype="int16", **k), "biomass": _write(tmp_path, "b.tif", agb, dtype="int16", **k)}
    got = _forest(files, COVER).result
    assert got["result"]["loss"]["pixels"] == 400 and got["emissions"]["agb"] == pytest.approx(150)
    assert 0.6 < got["result"]["validPixels"] / 3600 < 0.95
