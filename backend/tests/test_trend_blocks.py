"""The Mann–Kendall S and Theil–Sen slope are computed pair-block by pair-block, exactly as from all pairs at once."""

from __future__ import annotations

import tracemalloc

import numpy as np
import pytest

from terrax.processing import stats
from terrax.processing.stats import trend_test


def _all_pairs(x, y):
    """The textbook computation: every pair in memory at once."""
    order = np.argsort(np.asarray(x, float), kind="stable")
    xs, ys = np.asarray(x, float)[order], np.asarray(y, float)[order]
    i, j = np.triu_indices(xs.size, k=1)
    d, dx = ys[j] - ys[i], xs[j] - xs[i]
    return float(np.sign(d).sum()), float(np.median(d[dx != 0] / dx[dx != 0])) if (dx != 0).any() else 0.0


@pytest.mark.parametrize(("limit", "block", "bins"), [(1_000_000, 2_000_000, 65_536), (50, 400, 4), (1, 300, 2), (3, 250, 3)])
def test_blocks_match_all_pairs(monkeypatch, limit, block, bins):
    # Small limits force several blocks and several narrowing passes on these short series.
    monkeypatch.setattr(stats, "SELECT_LIMIT", limit)
    monkeypatch.setattr(stats, "PAIR_BLOCK", block)
    monkeypatch.setattr(stats, "BINS", bins)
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
            x = np.arange(n) / 365.25 + 2000  # slopes equal but for rounding: the bins cannot split them
            y = np.round(np.arange(n) * 0.5)
        s, sen = _all_pairs(x, y)
        t = trend_test(x, y)
        assert t.s == s
        assert t.sen_slope == pytest.approx(sen, rel=1e-12, abs=1e-12)


def test_memory_stays_bounded():
    n = 6000  # 18 million pairs: about 0.7 GB held at once by the textbook computation
    rng = np.random.default_rng(2)
    x = 2000 + np.arange(n) / 365.25
    y = rng.normal(0, 1, n) + 0.05 * (x - 2000)
    tracemalloc.start()
    t = trend_test(x, y)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 250e6
    assert t.direction == "increasing" and t.sen_slope == pytest.approx(0.05, abs=0.01)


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
