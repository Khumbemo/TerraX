"""Disturbances with a seasonal model (tools/raster/seasonal.py): any month, several breaks per pixel, recovery."""

import numpy as np
import pytest

from tests.areas import ground_at
from tests.test_tools import run, run_err

# Monthly NDVI with an annual cycle (amplitude 0.15, peak in August), noise σ 0.02 and 30 % of dates clouded.
T = 2017 + np.arange(72) / 12 + 1 / 24
SEASON = 0.6 + 0.15 * np.cos(2 * np.pi * (T - 0.6))


def G(grid_ha: float) -> float:
    """Ground hectares of `grid_ha` hectares of this file's UTM grid (tests/areas.py)."""
    return ground_at(grid_ha, 32646, 600000, 2850000)


def _pixels(y: np.ndarray, n: int = 300, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = y[:, None] + rng.normal(0, 0.02, (y.size, n))
    out[rng.random(out.shape) < 0.3] = np.nan
    return out


def test_a_seasonal_cycle_is_not_a_disturbance():
    from terrax.tools.raster.seasonal import fit_seasonal

    r = fit_seasonal(T, _pixels(SEASON), 0.15)
    assert r["valid"].all() and (r["count"] == 0).all()


def test_two_disturbances_are_found_and_dated():
    from terrax.tools.raster.seasonal import fit_seasonal

    y = np.where(T >= 2018.5, SEASON - 0.3 + 0.05 * np.clip(T - 2018.5, 0, None), SEASON)
    y = np.where(T >= 2021.5, y - 0.25, y)
    r = fit_seasonal(T, _pixels(y), 0.15)
    assert (r["count"] == 2).mean() > 0.97
    first, second = T[r["index"][r["count"] == 2, 0]], T[r["index"][r["count"] == 2, 1]]
    # Dated by the first clear observation in the drop: the month it happened, or the next clear one.
    assert np.median(first) == pytest.approx(2018.54, abs=0.05) and np.percentile(first, 95) < 2018.8
    assert np.median(second) == pytest.approx(2021.54, abs=0.05)
    assert np.nanmedian(r["magnitude"][:, 0]) == pytest.approx(-0.3, abs=0.03) and np.nanmedian(r["magnitude"][:, 1]) == pytest.approx(-0.25, abs=0.03)


def test_recovery_is_the_share_of_the_drop_regained():
    from terrax.tools.raster.seasonal import fit_seasonal

    y = np.where(T >= 2019.0, SEASON - 0.3 + 0.06 * np.clip(T - 2019.0, 0, None), SEASON)  # regrows 0.06 a year
    r = fit_seasonal(T, _pixels(y), 0.15)
    assert (r["count"] == 1).all()
    expected = 0.06 * (T[-1] - 2019.0) / 0.3
    assert np.nanmedian(r["recovery"]) == pytest.approx(expected, abs=0.05)


def test_a_drop_in_the_first_year_is_not_detectable_and_causes_no_false_breaks():
    from terrax.tools.raster.seasonal import fit_seasonal

    r = fit_seasonal(T, _pixels(np.where(T >= 2017.5, SEASON - 0.3, SEASON)), 0.15)
    assert (r["count"] == 0).all()


def _cloudy_and_disturbed() -> np.ndarray:
    """48 pixels with 40 % of dates missing: stable, cleared once, twice or three times, slowly degraded, hazy."""
    rng = np.random.default_rng(12)
    y = np.repeat(SEASON[:, None], 48, axis=1)
    for p in range(48):
        for cut in np.sort(rng.uniform(2018.3, 2022.3, p % 4)):
            y[:, p] -= np.where(T >= cut, 0.3 * np.exp(-np.clip(T - cut, 0, None) * (p % 3) / 2), 0)
        if p % 8 == 4:
            y[:, p] -= 0.05 * (T - T[0])
    y += rng.normal(0, 0.02, y.shape) - np.where(rng.random(y.shape) < 0.05, 0.4, 0)
    y = np.round(y, 3)  # the same numbers on every computer
    y[rng.random(y.shape) < 0.4] = np.nan
    return y


def _sigma(residuals: np.ndarray) -> float:
    """The usual size of the model's errors: 1.4826 × their median absolute value, scaled up for the four fitted coefficients."""
    n = residuals.size
    return float(1.4826 * np.median(np.abs(residuals)) * np.sqrt(n / (n - 4)))


def _plain(t: np.ndarray, v: np.ndarray, min_drop: float, consecutive: int, sigma_of=_sigma):
    """The model of one pixel written out plainly, with numpy's least squares fitted anew at every observation: the date numbers and
    sizes of its drops, whether a model could be started, and the recovery."""
    date = np.flatnonzero(np.isfinite(v))
    s, y = t[date] - np.floor(t.min()), v[date]
    x = np.column_stack([np.ones_like(s), s, np.cos(2 * np.pi * s), np.sin(2 * np.pi * s)])
    drops: list[tuple[int, float]] = []
    valid, recovery, before, start = False, np.nan, np.nan, 0
    while True:
        j = start + 8
        while j <= s.size and s[j - 1] - s[start] < 1:
            j += 1
        if j > s.size:
            return drops, valid, recovery
        used = list(range(start, j))
        beta = np.linalg.lstsq(x[used], y[used], rcond=None)[0]
        res = y[used] - x[used] @ beta
        limit = max(3 * sigma_of(res), min_drop)
        if abs(beta[1]) * (s[j - 1] - s[start]) >= limit or abs(res[0]) >= limit or abs(res[-1]) >= limit:
            start += 1
            continue
        valid, run = True, []
        for i in range(j, s.size):
            r = y[i] - x[i] @ beta
            if r <= -max(3 * sigma_of(y[used] - x[used] @ beta), min_drop):
                run.append((i, r))
                if len(run) == consecutive:
                    break
            else:
                run = []
                used.append(i)
                beta = np.linalg.lstsq(x[used], y[used], rcond=None)[0]
        if len(run) < consecutive:
            if drops:
                u = np.array(used)
                level, back = y[u] - x[u] @ beta + beta[0] + beta[1] * s[u], s[u] - s[-1]
                near = back >= -0.5 if (back >= -0.5).sum() >= 3 else np.arange(u.size) >= u.size - 3
                far = (back >= -2) | near
                slope = np.polyfit(back[far], level[far], 1)[0]
                recovery = 1 - (before - (level[near].mean() - slope * back[near].mean())) / -drops[-1][1]
            return drops, valid, recovery
        start = run[0][0]
        drops.append((int(date[start]), float(np.mean([r for _, r in run]))))
        before, recovery = beta[0] + beta[1] * s[start], np.nan


@pytest.mark.parametrize("consecutive", [2, 3, 5])
def test_results_are_those_of_the_model_fitted_anew_at_every_observation(consecutive):
    from terrax.tools.raster.seasonal import fit_seasonal

    y = _cloudy_and_disturbed()
    r = fit_seasonal(T, y, 0.15, consecutive=consecutive)
    dropped = 0
    for p in range(y.shape[1]):
        drops, valid, recovery = _plain(T, y[:, p], 0.15, consecutive)
        n = int(r["count"][p])
        assert (r["index"][p, :n].tolist(), bool(r["valid"][p])) == ([d for d, _ in drops], valid)
        assert r["magnitude"][p, :n] == pytest.approx([m for _, m in drops], abs=1e-6)
        assert r["recovery"][p] == pytest.approx(recovery, abs=1e-5, nan_ok=True)
        dropped += n
    assert dropped > 30


def _forest_with_bad_dates(drop: float, n: int = 400) -> tuple[np.ndarray, np.ndarray]:
    """Six years of forest with an image every half-month, noise 0.03, a third clouded, and one clear date in eight spoilt by snow, shadow or haze
    that the cloud mask let through. `drop` is lost for good from 2020.5."""
    t = 2017 + np.arange(144) / 24
    rng = np.random.default_rng(4)
    y = np.repeat((0.75 + 0.08 * np.cos(2 * np.pi * (t - 0.6)))[:, None], n, axis=1) + rng.normal(0, 0.03, (t.size, n))
    y -= np.where(rng.random(y.shape) < 0.125, rng.uniform(0.15, 0.6, y.shape), 0)
    y[t >= 2020.5] -= drop
    y[rng.random(y.shape) < 1 / 3] = np.nan
    return t, y


def test_a_few_bad_dates_do_not_hide_a_real_loss():
    """With the root-mean-square error as σ, the bad dates raise the drop the model asks for, and 4 in 10 of these losses pass unseen. A bad date right
    before the loss counts as its first low date, so up to three images early is as near as this model can date it."""
    from terrax.tools.raster.seasonal import fit_seasonal

    t, y = _forest_with_bad_dates(0.3)
    r = fit_seasonal(t, y, 0.15)
    when = t[np.where(r["index"] >= 0, r["index"], 0)]
    found = ((r["index"] >= 0) & (when >= 2020.5 - 3.5 / 24) & (when <= 2020.9)).any(axis=1)
    assert found.mean() > 0.9


def test_bad_dates_in_forest_that_stays_are_not_losses():
    from terrax.tools.raster.seasonal import fit_seasonal

    t, y = _forest_with_bad_dates(0.0)
    assert (fit_seasonal(t, y, 0.15)["count"] > 0).mean() < 0.01


def test_five_low_dates_in_a_row_confirm_a_drop_unless_another_number_is_set():
    from terrax.tools.raster.seasonal import fit_seasonal

    y = np.repeat(SEASON[:, None], 2, axis=1) + np.random.default_rng(1).normal(0, 0.01, (T.size, 2))
    y[40:44, 0] -= 0.3  # four low dates, then normal again
    y[40:45, 1] -= 0.3  # five
    assert fit_seasonal(T, y, 0.15)["count"].tolist() == [0, 1]
    assert fit_seasonal(T, y, 0.15, consecutive=4)["count"].tolist() == [1, 1]


def test_the_drop_each_pixel_needed_is_given():
    """0.15 where the forest is steady; 3σ where it is not."""
    from terrax.tools.raster.seasonal import fit_seasonal

    rng = np.random.default_rng(2)
    y = np.column_stack([SEASON + rng.normal(0, s, T.size) for s in (0.01, 0.08)] + [np.full(T.size, np.nan)])
    need = fit_seasonal(T, y, 0.15)["needed"]
    assert need[0] == 0.15 and need[1] == pytest.approx(0.24, abs=0.05) and np.isnan(need[2])


def _series(client, tmp_path, n: int, noise: float) -> list[str]:
    import rasterio
    from rasterio.transform import from_origin

    rng, ids = np.random.default_rng(8), []
    for m in range(n):
        t = 2019 + m // 12 + (m % 12 + 0.5) / 12
        a = (0.6 + 0.15 * np.cos(2 * np.pi * (t - 0.6)) + rng.normal(0, noise, (20, 20))).astype(np.float32)
        p = tmp_path / f"ndvi_{2019 + m // 12}-{m % 12 + 1:02d}-15.tif"
        with rasterio.open(p, "w", driver="GTiff", width=20, height=20, count=1, dtype="float32", crs="EPSG:32646", transform=from_origin(600000, 2850000, 10, 10)) as f:
            f.write(a, 1)
        with p.open("rb") as fh:
            ids.append(client.post("/api/files", files={"file": (p.name, fh, "image/tiff")}).json()["id"])
    return ids


def test_the_report_says_how_large_a_drop_was_really_needed(client, tmp_path):
    seasonal = {"mapBreaks": True, "minDrop": 0.15, "breakModel": "seasonal"}
    ids = _series(client, tmp_path, 36, 0.08)
    res = run(client, "stack", {"files": ids}, seasonal | {"index": "ndvi"})
    b = res["breaks"]
    assert b["consecutive"] == 5 and b["neededMedian"] == pytest.approx(0.24, abs=0.04) and b["neededMorePixels"] > 300
    line = next(x for x in res["markdown"].splitlines() if x.startswith("**Smaller losses can be missing:**"))
    assert f"{b['neededMorePixels'] / b['analysedPixels'] * 100:.0f} % of the pixels" in line and f"{b['neededMedian']:.2f}" in line
    assert "missed 45 % in NDVI and 27 % in NBR" in res["markdown"]  # measured with these settings; NBR is the better index for forest
    # Where no pixel needed more than the smallest drop set, there is nothing to warn of.
    steady = tmp_path / "steady"
    steady.mkdir()
    res = run(client, "stack", {"files": _series(client, steady, 36, 0.01)}, seasonal)
    assert res["breaks"]["neededMorePixels"] == 0 and "Smaller losses" not in res["markdown"]


def test_a_series_too_short_for_five_says_what_to_do(client, tmp_path):
    ids = _series(client, tmp_path, 13, 0.02)
    seasonal = {"mapBreaks": True, "breakModel": "seasonal"}
    message = run_err(client, "stack", {"files": ids[:11] + ids[12:]}, seasonal)
    assert "at least 13 dates" in message and "Confirm after" in message
    assert run(client, "stack", {"files": ids}, seasonal)["breaks"]["consecutive"] == 5
    assert run(client, "stack", {"files": ids[:11] + ids[12:]}, seasonal | {"consecutive": 3})["breaks"]["consecutive"] == 3


def test_the_series_tool_maps_repeated_disturbances_and_recovery(client, tmp_path):
    """48 monthly NDVI images (2018–2021) at 10 m, 40 × 40 px. Rows 0–19 of the left half are cleared in July 2019 and
    regrow 0.1 a year; rows 20–39 are cleared then too and again in January 2021. The right half is stable forest."""
    import rasterio
    from rasterio.transform import from_origin

    rng = np.random.default_rng(7)
    ids, months = [], [(2018 + m // 12, m % 12 + 1) for m in range(48)]
    for year, month in months:
        t = year + (month - 0.5) / 12
        a = np.full((40, 40), 0.6 + 0.15 * np.cos(2 * np.pi * (t - 0.6)))
        if t >= 2019.5:
            a[:, :20] -= 0.3 - 0.1 * (t - 2019.5)
        if t >= 2021.0:
            a[20:, :20] -= 0.3
        a = (a + rng.normal(0, 0.02, a.shape)).astype(np.float32)
        a[rng.random(a.shape) < 0.2] = np.nan
        p = tmp_path / f"ndvi_{year}-{month:02d}-15.tif"
        with rasterio.open(p, "w", driver="GTiff", width=40, height=40, count=1, dtype="float32", crs="EPSG:32646", transform=from_origin(600000, 2850000, 10, 10), nodata=np.nan) as f:
            f.write(a, 1)
        with p.open("rb") as fh:
            ids.append(client.post("/api/files", files={"file": (p.name, fh, "image/tiff")}).json()["id"])
    res = run(client, "stack", {"files": ids}, {"mapBreaks": True, "minDrop": 0.15, "breakModel": "seasonal"})
    b = res["breaks"]
    assert b["model"] == "seasonal" and b["analysedPixels"] == 1600
    assert b["disturbedHa"] == pytest.approx(8, abs=0.1)  # the left half: 800 px of 100 m²; the stable right half has no false breaks
    assert b["repeatedHa"] == pytest.approx(4, abs=0.1)
    first = {x["date"]: x["ha"] for x in b["byDate"]}
    assert sum(ha for d, ha in first.items() if "2019-07-15" <= d <= "2019-10-15") == pytest.approx(8, abs=0.1)
    again = sum(x["ha"] for x in b["allByDate"] if "2021-01-15" <= x["date"] <= "2021-04-15")
    assert again == pytest.approx(4, abs=0.1)
    md = res["markdown"]
    assert "CCDC" in md and f"Disturbed more than once: {G(4):.4g} ha" in md and "All disturbances, by date" in md

    def tif(name):
        p = tmp_path / name
        p.write_bytes(client.get(next(d["url"] for d in res["downloads"] if d["filename"] == name)).content)
        with rasterio.open(p) as f:
            return f.read(1)

    count, recovery = tif("disturbance_count.tif"), tif("disturbance_recovery.tif")
    assert (count[:20, :20] == 1).mean() > 0.97 and (count[20:, :20] == 2).mean() > 0.97 and (count[:, 20:] == 0).all()
    # Regrowth of 0.1 a year from July 2019 to December 2021 regains about 0.24 of the 0.3 drop.
    assert np.nanmedian(recovery[:20, :20]) == pytest.approx(0.1 * (2021 + 11.5 / 12 - 2019.5) / 0.3, abs=0.1)
    latest = tif("disturbance_latest_date.tif")
    dates = b["dates"]
    assert all("2021-01-15" <= dates[k] <= "2021-04-15" for k in latest[20:, :20].ravel())
    # The seasonal model needs a year of data and enough dates.
    assert "over more than a year" in run_err(client, "stack", {"files": ids[:10]}, {"mapBreaks": True, "breakModel": "seasonal"})
    assert "single (one drop" in run_err(client, "stack", {"files": ids}, {"mapBreaks": True, "breakModel": "ccdc"})
