"""The single-drop model maps a drop only where the series really fell. Until January 2027 the information criterion alone decided, so land that varies
from year to year and growth that levels off were mapped as disturbed. Every series here is made up; its right answer is known."""

from __future__ import annotations

import numpy as np
import pytest

from terrax.tools.raster.breaks import fit_breaks


def _after(rows, sd=0.0, n=1, seed=0, min_drop=0.15):
    y = np.asarray(rows, dtype=float)[:, None] + np.random.default_rng(seed).normal(0, sd, (len(rows), n)) if sd else np.repeat(np.asarray(rows, dtype=float)[:, None], n, axis=1)
    return fit_breaks(np.arange(len(rows)) + 2017.5, y, min_drop)


@pytest.mark.parametrize(("years", "at_most"), [(6, 0.12), (8, 0.12), (12, 0.11)])
def test_land_that_varies_without_change_is_seldom_mapped(years, at_most):
    """A standard deviation of 0.10 between years gave 25, 22 and 18 % false drops."""
    assert (_after([0.5] * years, 0.10, 4000)[0] >= 0).mean() < at_most


def test_growth_that_levels_off_is_no_drop():
    assert _after([0.2, 0.3, 0.4, 0.5, 0.6, 0.6, 0.6, 0.6])[0][0] == -1
    assert (_after([0.2, 0.3, 0.4, 0.5, 0.6, 0.6, 0.6, 0.6], 0.03, 2000)[0] >= 0).mean() < 0.01


def test_a_single_low_year_is_no_lasting_drop():
    """The second value after the drop must be low too."""
    assert _after([0.80, 0.81, 0.79, 0.80, 0.55, 0.82])[0][0] == -1


@pytest.mark.parametrize(("rows", "k"), [
    ([0.85] * 5 + [0.35, 0.40, 0.45], 5),  # old forest, cut
    ([0.8] * 5 + [0.6, 0.61, 0.6], 5),  # thinned
    ([0.25, 0.45, 0.62, 0.75, 0.80, 0.35, 0.38, 0.45], 5),  # bare in the first year, grown up, cut again at a level above the first
    ([0.25, 0.35, 0.45, 0.55, 0.65, 0.72, 0.78, 0.80, 0.82, 0.35, 0.40, 0.45], 9),
    ([0.20, 0.55, 0.75, 0.80, 0.30, 0.40, 0.50, 0.60], 4),
])
def test_real_losses_keep_their_date(rows, k):
    after, before, c, _ = _after(rows)
    assert (after[0], before[0]) == (k, k - 1) and c[0] < -0.15
    assert (_after(rows, 0.02, 2000)[0] == k).mean() > 0.9


def test_cloudy_dates_do_not_count_as_values():
    """The two values after the drop, and those before it, are the clear ones."""
    after, before, _, n = _after([0.85, np.nan, 0.84, 0.86, 0.85, np.nan, 0.35, np.nan, 0.38, 0.4])
    assert (after[0], before[0], n[0]) == (6, 4, 7)


def test_each_place_is_judged_by_itself():
    rows = np.array([[0.85] * 5 + [0.35, 0.4, 0.45], [0.2, 0.3, 0.4, 0.5, 0.6, 0.6, 0.6, 0.6], [0.25, 0.45, 0.62, 0.75, 0.8, 0.35, 0.38, 0.45], [np.nan] * 8]).T
    after, before, c, _ = fit_breaks(np.arange(8) + 2017.5, rows, 0.15)
    assert after.tolist() == [5, -1, 5, -1] and before.tolist() == [4, -1, 4, -1] and np.isfinite(c).tolist() == [True, False, True, False]
