"""The setting for uploaded Sentinel-2 images (`s2Offset`): whether 1000 was added to the stored numbers. TerraX works it out from
the image; where the image cannot tell, the tool stops and asks, naming every such image, instead of assuming one of the two."""

from __future__ import annotations

import numpy as np
import pytest

from terrax.processing.indices import reflectance_scale
from tests.test_s2_offset import ROLES, _stack, _stand
from tests.test_tools import run

#: NDVI of the dry ground of _stand: (0.28 − 0.20) / (0.28 + 0.20).
DRY_NDVI = 0.08 / 0.48


def _ask(client, tool, inputs, params):
    """A job that stops with the question: its message, and the images it asks about."""
    job = client.post("/api/jobs", json={"tool": tool, "inputs": inputs, "params": params}).json()
    assert job["state"] == "error", job.get("message")
    assert job["ask"]["setting"] == "s2Offset", job
    return job["message"], job["ask"]["images"]


def _refused(client, tool, inputs, params):
    job = client.post("/api/jobs", json={"tool": tool, "inputs": inputs, "params": params}).json()
    assert job["state"] == "error" and "ask" not in job, job
    return job["message"]


@pytest.mark.parametrize(("said", "offset", "kind"), [("added", -0.1, "s2-offset"), ("none", 0.0, "s2")])
def test_what_the_person_says_settles_an_image_that_cannot_tell(said, offset, kind):
    dry = _stand(4, share=0.0)
    scale, got, note, k = reflectance_scale([dry["nir"] + 1000, dry["red"] + 1000], said=said)
    assert (k, scale, got) == (kind, pytest.approx(1e-4), pytest.approx(offset)) and "Sentinel-2 numbers set by hand" in note


@pytest.mark.parametrize(("added", "said", "kind"), [(1000, "none", "s2"), (0, "added", "s2-offset")])
def test_a_setting_the_image_speaks_against_is_followed_and_reported(added, said, kind):
    b = {k: v + added for k, v in _stand(1).items()}
    _, offset, note, k = reflectance_scale([b["nir"], b["red"]], (b["red"], b["nir"]), said=said)
    assert k == kind and offset == pytest.approx(-0.1 if said == "added" else 0.0)
    assert "Sentinel-2 numbers set by hand" in note and "suggests the opposite" in note and "vegetation" in note


def test_a_setting_the_image_agrees_with_raises_no_doubt():
    b = {k: v + 1000 for k, v in _stand(1).items()}
    note = reflectance_scale([b["nir"], b["red"]], (b["red"], b["nir"]), said="added")[2]
    assert "Sentinel-2 numbers set by hand" in note and "opposite" not in note


@pytest.mark.parametrize("said", ["added", "none"])
@pytest.mark.parametrize(("value", "what"), [(0.3, "reflectance"), (20000.0, "Landsat")])
def test_the_setting_is_refused_for_numbers_that_are_not_sentinel_2(said, value, what):
    """Landsat numbers taken as Sentinel-2 would give wrong indices, and 1000 cannot have been added to 0.3."""
    with pytest.raises(ValueError, match=what):
        reflectance_scale([np.full((50, 50), value)], said=said)


@pytest.mark.parametrize("mode", ["ndvi", "burn"])
def test_forest_loss_asks_about_every_image_it_cannot_tell(client, tmp_path, mode):
    dry, wood = _stand(4, share=0.0), _stand(3)
    a, b = _stack(tmp_path, client, "dry_2021.tif", dry, 0), _stack(tmp_path, client, "dry_2022.tif", dry, 1000)
    params = {"mode": mode, "bandsA": ROLES, "bandsB": ROLES}
    message, images = _ask(client, "forest", {"a": a, "b": b}, params)
    assert images == [a, b] and "dry_2021.tif" in message and "dry_2022.tif" in message and "s2Offset" not in message
    green = _stack(tmp_path, client, "wood_2021.tif", wood, 0)
    message, images = _ask(client, "forest", {"a": green, "b": b}, params)
    assert images == [b] and "wood_2021.tif" not in message


@pytest.mark.parametrize("mode", ["ndvi", "burn"])
def test_forest_loss_reads_each_image_as_it_was_set(client, tmp_path, mode):
    """The same dry ground in both formats: no change, when each date is read the way it was stored."""
    dry = _stand(4, share=0.0)
    ids = {"a": _stack(tmp_path, client, "dry_2021.tif", dry, 0), "b": _stack(tmp_path, client, "dry_2022.tif", dry, 1000)}
    params = {"mode": mode, "bandsA": ROLES, "bandsB": ROLES, "s2Offset": {"a": "none", "b": "added"}}
    r = run(client, "forest", ids, params)["result"]
    change = r["meanDelta"] if mode == "ndvi" else r["meanDnbr"]
    assert change == pytest.approx(0, abs=1e-3)
    assert [n.split(":")[0] for n in r["notes"] if "Sentinel-2 numbers set by hand" in n] == ["dry_2021.tif", "dry_2022.tif"], r["notes"]
    wrong = run(client, "forest", ids, params | {"s2Offset": "none"})["result"]  # one word is for every image
    assert abs(wrong["meanDelta"] if mode == "ndvi" else wrong["meanDnbr"]) > 0.005


def test_images_in_between_are_asked_about_and_set_by_id_or_name(client, tmp_path):
    dry, wood = _stand(4, share=0.0), _stand(3)
    a, b = (_stack(tmp_path, client, f"S2_{y}-12-20.tif", wood, n) for y, n in ((2019, 0), (2024, 1000)))
    mid = _stack(tmp_path, client, "S2_2022-12-20.tif", dry, 1000)
    inputs = {"a": a, "b": b, "between": [mid]}
    params = {"mode": "ndvi", "bandsA": ROLES, "bandsB": ROLES, "bandsBetween": ROLES}
    assert _ask(client, "forest", inputs, params)[1] == [mid]
    for key in (mid, "S2_2022-12-20.tif"):
        notes = run(client, "forest", inputs, params | {"s2Offset": {key: "added"}})["result"]["notes"]
        assert sum("Sentinel-2 numbers set by hand" in n for n in notes) == 1


def test_an_image_lined_up_with_the_other_keeps_its_setting(client, tmp_path):
    from tests.test_water import E0, N0, _tif

    dry = _stand(4, share=0.0)
    bands = [dry[k] + 1000 for k in ROLES]
    a = _tif(tmp_path, client, "S2_2023-01-10.tif", bands, 20, nodata=None)
    b = _tif(tmp_path, client, "S2_2024-01-10.tif", [x[:200, :200] for x in bands], 20, nodata=None, origin=(E0 + 50, N0 - 50))
    for tool, params in (("forest", {"mode": "ndvi", "bandsA": ROLES, "bandsB": ROLES}), ("water", {"bands": ROLES, "threshold": 0})):
        assert _ask(client, tool, {"a": a, "b": b}, params)[1] == [a, b], tool
        notes = run(client, tool, {"a": a, "b": b}, params | {"s2Offset": "added"})["result"]["notes"]
        assert sum("Sentinel-2 numbers set by hand" in n for n in notes) == 2, tool


def test_water_asks_and_reads_each_image_as_it_was_set(client, tmp_path):
    dry = _stand(4, share=0.0)
    a, b = _stack(tmp_path, client, "S2_2021-01-10.tif", dry, 0), _stack(tmp_path, client, "S2_2023-01-10.tif", dry, 1000)
    params = {"bands": ROLES, "threshold": 0}
    assert _ask(client, "water", {"a": a}, params)[1] == [a]
    assert _ask(client, "water", {"a": a, "b": b}, params)[1] == [a, b]
    r = run(client, "water", {"a": a, "b": b}, params | {"s2Offset": {"a": "none", "b": "added"}})["result"]
    assert sum("Sentinel-2 numbers set by hand" in n for n in r["notes"]) == 2


@pytest.mark.parametrize("threshold", ["auto", 0])
def test_water_over_time_asks_once_about_all_the_images_it_cannot_tell(client, tmp_path, threshold):
    dry, wood = _stand(4, share=0.0), _stand(3)
    ids = [_stack(tmp_path, client, f"S2_{d}.tif", x, 1000) for d, x in (("2023-03-01", dry), ("2023-01-01", dry), ("2023-02-01", wood))]
    params = {"bands": ROLES, "threshold": threshold}
    message, images = _ask(client, "water", {"images": ids}, params)
    assert images == [ids[1], ids[0]] and "S2_2023-02-01.tif" not in message  # in date order
    notes = run(client, "water", {"images": ids}, params | {"s2Offset": {ids[0]: "added", ids[1]: "added"}})["result"]["notes"]
    assert sum("Sentinel-2 numbers set by hand" in n for n in notes) == 2


def test_satellite_imagery_asks_for_an_index_but_not_for_a_band(client, tmp_path):
    dry = _stack(tmp_path, client, "dry.tif", _stand(4, share=0.0), 1000)
    view = {"mode": "index", "index": "ndvi", "bands": ROLES}
    assert _ask(client, "raster", {"file": dry}, {"view": view})[1] == [dry]
    assert run(client, "raster", {"file": dry}, {"view": {"mode": "band", "band": 1}})["dataset"]["stats"]["mean"] == pytest.approx(3000, abs=5)
    ds = run(client, "raster", {"file": dry}, {"view": view | {"s2Offset": "added"}})["dataset"]
    assert ds["stats"]["mean"] == pytest.approx(DRY_NDVI, abs=2e-3)
    assert ds["view"]["s2Offset"] == "added" and any("Sentinel-2 numbers set by hand" in h for h in ds["hints"])
    assert run(client, "raster", {"file": dry}, {"view": view | {"s2Offset": "none"}})["dataset"]["stats"]["mean"] < DRY_NDVI - 0.03


def test_a_series_asks_once_and_reads_each_date_as_it_was_set(client, tmp_path):
    dry, wood = _stand(4, share=0.0), _stand(3)
    shots = (("2019-01-05", dry, 0), ("2020-01-05", wood, 0), ("2021-01-05", dry, 0), ("2023-01-05", dry, 1000), ("2024-01-05", dry, 1000))
    ids = [_stack(tmp_path, client, f"S2_{d}.tif", x, n) for d, x, n in shots]
    params = {"index": "ndvi", "bands": ROLES, "mapBreaks": True, "minDrop": 0.15}
    message, images = _ask(client, "stack", {"files": ids}, params)
    assert images == [ids[0], ids[2], ids[3], ids[4]] and "S2_2020-01-05.tif" not in message
    said = {ids[0]: "none", ids[2]: "none", ids[3]: "added", ids[4]: "added"}
    res = run(client, "stack", {"files": ids}, params | {"s2Offset": said})
    means = {x["date"]: x["mean"] for x in res["series"]["rows"]}
    for d in ("2019-01-05", "2021-01-05", "2023-01-05", "2024-01-05"):
        assert means[d] == pytest.approx(DRY_NDVI, abs=2e-3), d
    hand = [n.split(":")[0] for n in res["series"]["notes"] if "Sentinel-2 numbers set by hand" in n]
    assert hand == ["S2_2019-01-05.tif, S2_2021-01-05.tif", "S2_2023-01-05.tif, S2_2024-01-05.tif"]


def test_single_band_images_radar_and_hansen_are_never_asked_about(client, tmp_path):
    from tests.test_water import _tif

    flat = [_tif(tmp_path, client, f"ndvi_{y}-01-05.tif", [np.full((60, 60), v)], 20) for y, v in ((2021, 0.7), (2022, 0.6), (2023, 0.3))]
    run(client, "forest", {"a": flat[0], "b": flat[2]}, {"mode": "ndvi"})
    run(client, "stack", {"files": flat}, {"index": "ndvi", "bands": {}})
    run(client, "water", {"a": flat[0]}, {"threshold": 0})


@pytest.mark.parametrize(("said", "says"), [("yes", "auto, added, none or landsat"), ({"a": "perhaps"}, "auto, added, none or landsat"), (["added"], "auto, added, none or landsat"),
                                            ({"S2_2099.tif": "added"}, "S2_2099.tif")])
def test_a_setting_that_cannot_be_understood_is_refused(client, tmp_path, said, says):
    dry = _stand(4, share=0.0)
    ids = {"a": _stack(tmp_path, client, "dry_2021.tif", dry, 0), "b": _stack(tmp_path, client, "dry_2022.tif", dry, 1000)}
    assert says in _refused(client, "forest", ids, {"mode": "ndvi", "bandsA": ROLES, "bandsB": ROLES, "s2Offset": said})


def test_reflectance_needs_no_answer_and_refuses_one(client, tmp_path):
    """TerraX's own downloads hold reflectance from 0 to 1."""
    dry = {k: v / 10_000 for k, v in _stand(4, share=0.0).items()}
    ids = {"a": _stack(tmp_path, client, "own_2021.tif", dry, 0), "b": _stack(tmp_path, client, "own_2022.tif", {k: v * 1.01 for k, v in dry.items()}, 0)}
    params = {"mode": "ndvi", "bandsA": ROLES, "bandsB": ROLES}
    run(client, "forest", ids, params)
    assert "own_2021.tif" in _refused(client, "forest", ids, params | {"s2Offset": {"a": "added"}})


def test_the_command_line_says_which_setting_to_use(tmp_path):
    import rasterio
    from rasterio.transform import from_origin

    from terrax.local import TerraxError
    from terrax.local import run as run_local

    dry = _stand(4, share=0.0)
    files = []
    for name, added in (("dry_2021.tif", 0), ("dry_2022.tif", 1000)):
        p = tmp_path / name
        with rasterio.open(p, "w", driver="GTiff", width=300, height=300, count=5, dtype="uint16", crs="EPSG:32646", transform=from_origin(500000, 2800000, 10, 10)) as d:
            d.write(np.stack([dry[k] + added for k in ROLES]).astype("uint16"))
        files.append(p)
    inputs = {"a": files[0], "b": files[1]}
    params = {"mode": "ndvi", "bandsA": ROLES, "bandsB": ROLES}
    with pytest.raises(TerraxError, match="s2Offset"):
        run_local("forest", inputs, params)
    r = run_local("forest", inputs, params | {"s2Offset": {"dry_2021.tif": "none", "dry_2022.tif": "added"}})
    assert r.result["result"]["meanDelta"] == pytest.approx(0, abs=1e-3)
