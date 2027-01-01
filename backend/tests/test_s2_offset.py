"""Telling Sentinel-2 numbers that carry ESA's 2022 offset (+1000) from those that do not (processing/indices.py).

The shapes below follow real L2A scenes: with the offset a scene still holds some values under 1000 (ESA added it so that
slightly negative reflectance is not cut off), but hardly any under 800; without it, dark ground and water lie far below."""

from __future__ import annotations

import numpy as np
import pytest

from terrax.processing.indices import reflectance_scale

N = 2000  # the analysis grid of a large square scene


def _land(seed: int, low: float, mid: float) -> np.ndarray:
    """Values that start near `low`, with most of them around `mid`."""
    return (low + np.random.default_rng(seed).gamma(4, (mid - low) / 4, (N, N))).astype(np.float32)


def test_one_dark_column_does_not_decide_for_the_image():
    """The sample took every 200th value of a 2,000-wide grid, which are ten whole columns. In a scene of 9 November 2023
    (T46RFR) the first of them ran along the dark rim of the swath, and the offset was missed."""
    green, swir = _land(1, 1100, 1900), _land(2, 1060, 2900)
    green[:, 0] = np.linspace(900, 999, N)
    assert reflectance_scale([green, swir])[3] == "s2-offset"


def test_an_image_is_judged_the_same_whichever_way_it_is_turned():
    green, swir = _land(1, 1100, 1900), _land(2, 1060, 2900)
    green[:, 0] = np.linspace(900, 999, N)
    kinds = {reflectance_scale([np.rot90(green, k), np.rot90(swir, k)])[3] for k in range(4)}
    assert kinds == {"s2-offset"}


def test_slightly_negative_reflectance_is_expected_with_the_offset():
    """3 to 7 % of the values of a real scene with low winter sun (T16TFS, 30 December 2026) lie between 820 and 1000."""
    green, nir = _land(3, 1000, 2200), _land(4, 1000, 3000)
    rng = np.random.default_rng(5)
    for band in (green, nir):
        dark = rng.random((N, N)) < 0.05
        band[dark] = rng.uniform(850, 1000, int(dark.sum()))
    scale, offset, note, kind = reflectance_scale([green, nir])
    assert (scale, offset, kind) == (pytest.approx(1e-4), pytest.approx(-0.1), "s2-offset")
    assert "1000" in note


@pytest.mark.parametrize("share", [0.001, 0.05])
def test_a_few_truly_dark_cells_prove_there_is_no_offset(share):
    """Without the offset, shadow and water store 0 to 500, which would be a reflectance of −0.1 to −0.05."""
    green, swir = _land(6, 950, 1700), _land(7, 1100, 2500)
    dark = np.random.default_rng(8).random((N, N)) < share
    swir[dark] = np.random.default_rng(9).uniform(50, 500, int(dark.sum()))
    assert reflectance_scale([green, swir])[3] == "s2"


def _stand(seed: int, share: float = 1.0, shape=(300, 300)) -> dict[str, np.ndarray]:
    """Reflectance × 10,000 of dry ground (red 0.20, NIR 0.28) with forest (red 0.035 to 0.06, NIR 0.32) on `share` of it; no water and
    no deep shadow, so nothing is darker than a reflectance of 0.03."""
    rng = np.random.default_rng(seed)
    wood = rng.random(shape) < share
    at = lambda tree, soil, sd: np.where(wood, tree, soil) + rng.uniform(-sd, sd, shape)
    return {"green": at(600, 1500, 150), "red": at(475, 2000, 125), "nir": at(3200, 2800, 200), "swir1": at(1500, 3200, 200), "swir2": at(700, 2600, 150)}


@pytest.mark.parametrize(("added", "kind"), [(1000, "s2-offset"), (0, "s2")])
def test_dense_vegetation_tells_the_formats_apart_without_dark_ground(added, kind):
    """Leaves absorb red light, so where the near-infrared is far above red, red itself stores a few hundred, or 1000 more with the offset."""
    b = {k: v + added for k, v in _stand(1).items()}
    assert reflectance_scale([b["nir"], b["swir1"]])[3] == "s2-unknown"  # the two bands alone hold nothing dark
    scale, offset, note, got = reflectance_scale([b["nir"], b["swir1"]], (b["red"], b["nir"]))
    assert (got, scale, offset) == (kind, pytest.approx(1e-4), pytest.approx(-added / 1e4)) and "vegetation" in note


def test_a_handful_of_green_cells_in_a_desert_do_not_decide():
    """Dusty green in a desert can have a red reflectance of 0.13, which looks like 0.03 with the offset."""
    rng = np.random.default_rng(2)
    red, nir = rng.uniform(3000, 4000, (300, 300)), rng.uniform(3600, 4600, (300, 300))
    spot = np.zeros((300, 300), bool)
    spot[:15, :20] = True  # 0.3 %
    red[spot], nir[spot] = rng.uniform(1300, 1500, 300), rng.uniform(3700, 3900, 300)
    assert reflectance_scale([nir], (red, nir))[3] == "s2-unknown"


def _stack(tmp_path, client, name, b, added):
    from tests.test_water import _tif

    return _tif(tmp_path, client, name, [b[k] + added for k in ("green", "red", "nir", "swir1", "swir2")], 20, nodata=None)


ROLES = {"green": 0, "red": 1, "nir": 2, "swir1": 3, "swir2": 4}


@pytest.mark.parametrize("mode", ["ndvi", "burn"])
def test_an_unchanged_forest_shows_no_loss_across_the_change_of_format(client, tmp_path, mode):
    """One forest stored in the format before 2022 and in the one since. The later image was read without its offset, its NDVI fell
    from about 0.74 to 0.48, and the whole untouched forest was mapped as lost."""
    from tests.test_tools import run

    b = _stand(3)
    ids = {"a": _stack(tmp_path, client, "S2_2021-12-20.tif", b, 0), "b": _stack(tmp_path, client, "S2_2022-12-20.tif", b, 1000)}
    r = run(client, "forest", ids, {"mode": mode, "bandsA": ROLES, "bandsB": ROLES, "forestThreshold": 0.5, "lossThreshold": -0.2})["result"]
    assert r["patches"]["count"] == 0, r["patches"]
    notes = " ".join(r["notes"])
    assert "offset" in notes and "cannot be told" not in notes


def test_forest_loss_says_when_it_cannot_tell_the_format(client, tmp_path):
    """Dry ground alone fits both formats. NDVI depends on which one it is, so the result has to say that it was assumed."""
    from tests.test_tools import run

    b = _stand(4, share=0.0)
    ids = {"a": _stack(tmp_path, client, "dry_2021.tif", b, 0), "b": _stack(tmp_path, client, "dry_2022.tif", b, 1000)}
    r = run(client, "forest", ids, {"mode": "ndvi", "bandsA": ROLES, "bandsB": ROLES, "forestThreshold": 0.5, "lossThreshold": -0.2})["result"]
    said = [n for n in r["notes"] if "cannot be told" in n]
    assert [n.split(":")[0] for n in said] == ["dry_2021.tif", "dry_2022.tif"], r["notes"]
