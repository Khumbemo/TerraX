"""The Mann–Kendall S and Theil–Sen slope of a long series are exactly those of all pairs at once, in little memory."""

from __future__ import annotations

import math
import tracemalloc

import numpy as np
import pytest

from terrax.processing import stats
from terrax.processing.stats import trend_test

#: S and the slope of the two long records below, from every pair at once.
LONG = {False: (3210334.0, 0.058849387040280095), True: (-11255.0, 0.0)}


def _all_pairs(x, y):
    """The textbook computation: every pair in memory at once."""
    order = np.argsort(np.asarray(x, float), kind="stable")
    xs, ys = np.asarray(x, float)[order], np.asarray(y, float)[order]
    i, j = np.triu_indices(xs.size, k=1)
    d, dx = ys[j] - ys[i], xs[j] - xs[i]
    return float(np.sign(d).sum()), float(np.median(d[dx != 0] / dx[dx != 0])) if (dx != 0).any() else 0.0


def _series(rng, n, kind):
    x = np.sort(rng.uniform(2000, 2030, n))
    if kind == "tied dates":
        x = np.round(x, 1)
    y = rng.integers(0, 3, n).astype(float) if kind == "values 0, 1 and 2" else rng.normal(0, 1, n) + 0.05 * (x - 2000)
    return x, y


@pytest.fixture(params=["as called", "compiled", "compiled, narrowed to the end"])
def way(request, monkeypatch):
    """A short series is computed from all its pairs at once and a long one in compiled loops: both, on every series."""
    if request.param != "as called":
        monkeypatch.setattr(stats, "ALL_AT_ONCE", 0)
    if request.param == "compiled, narrowed to the end":
        monkeypatch.setattr("terrax.processing.pairs.SORT_LIMIT", 1)


@pytest.mark.parametrize("kind", ["no ties", "tied dates", "values 0, 1 and 2"])
def test_equal_to_the_median_of_all_slopes(way, kind):
    rng = np.random.default_rng(5)
    for n in [*range(4, 41), 300, 1000]:
        x, y = _series(rng, n, kind)
        t = trend_test(x, y)
        assert (t.s, t.sen_slope) == _all_pairs(x, y), n


def test_ties_flat_records_and_a_single_date(way):
    rng = np.random.default_rng(1)
    for trial in range(120):
        n = int(rng.integers(4, 120))
        x = np.round(rng.uniform(2000, 2010, n), int(rng.integers(0, 3)))  # rounding makes tied dates
        y = np.round(rng.normal(0, 1, n) + 0.1 * (x - 2000), int(rng.integers(0, 2)))  # and tied values
        if trial % 10 == 0:
            y[:] = 1.0
        if trial % 10 == 1:
            x[:] = 2005.0  # no pair has a slope
        if trial % 10 == 2:
            x = np.arange(n) / 365.25 + 2000  # slopes equal but for rounding
            y = np.round(np.arange(n) * 0.5)
        t = trend_test(x, y)
        assert (t.s, t.sen_slope) == _all_pairs(x, y), trial
        assert math.copysign(1, t.sen_slope) == 1 or t.sen_slope < 0  # a zero slope is never written "-0"


@pytest.mark.parametrize("dry", [False, True])
def test_long_record_is_exact_in_little_memory(dry):
    n = 6000  # 18 million pairs: about 0.7 GB held at once by the textbook computation
    rng = np.random.default_rng(2)
    x = 2000 + np.arange(n) / 365.25
    y = np.where(rng.random(n) < 0.7, 0.0, rng.gamma(0.6, 12, n)) if dry else rng.normal(0, 1, n) + 0.05 * (x - 2000)
    y = np.round(y, 2)  # the same numbers on every computer
    tracemalloc.start()
    t = trend_test(x, y)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 60e6
    if dry:
        assert t.sen_slope == 0.0  # 70 % dry days: almost half of all pairs are two dry days
    else:
        assert t.direction == "increasing" and t.sen_slope == pytest.approx(0.05, abs=0.01)
    assert (t.s, t.sen_slope) == LONG[dry]


@pytest.mark.parametrize("n", [900, 1200, 3000])
@pytest.mark.parametrize("filled", [[(0.5, -1)], [(0.1, 1), (0.9, -1)], [(k / 50, -1) for k in range(40)]], ids=["one", "both signs", "forty"])
def test_slopes_too_large_for_a_number_still_count(way, n, filled):
    """Some GIS programs write "no data" as the largest number there is: a slope to such a value is infinite."""
    x = 2000 + np.arange(n) / 365.25
    y = np.round(20 + 2 * np.sin(np.arange(n) * 1.7) + 0.01 * np.arange(n), 1)
    for at, sign in filled:
        y[int(at * n)] = sign * np.finfo(float).max
    with np.errstate(over="ignore"):
        assert trend_test(x, y).sen_slope == _all_pairs(x, y)[1]


@pytest.mark.parametrize("n", [900, 1500])
@pytest.mark.parametrize("sign", [1, -1])
def test_a_middle_slope_too_large_for_a_number_is_infinite(way, n, sign):
    with np.errstate(over="ignore"):
        assert trend_test(np.arange(n) * 1e-9, sign * np.linspace(-8e307, 8e307, n)).sen_slope == sign * np.inf


def test_each_column_is_analysed_once(client, monkeypatch):
    from terrax.processing import report
    from terrax.tools import table

    from .test_tools import run, sample

    seen: list[str] = []
    real = table.analyze_metric

    def counted(ds, column):
        seen.append(column)
        return real(ds, column)

    monkeypatch.setattr(table, "analyze_metric", counted)
    monkeypatch.setattr(report, "analyze_metric", counted)
    res = run(client, "table", {"file": sample(client, "monthly_climate_1990_2024_synthetic.csv")})
    assert seen and len(seen) == len(set(seen)) == len(res["analyses"])
