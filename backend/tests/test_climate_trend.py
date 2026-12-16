"""Known-answer tests: records with a seasonal cycle lead with the Seasonal Kendall test, not plain Mann–Kendall."""

from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pytest

from terrax.processing.analysis import analyze_metric
from terrax.processing.dates import decimal_year
from terrax.processing.report import table_report
from terrax.processing.table import read_table


def _table(tmp_path, dates, values, column="temperature"):
    path = tmp_path / "t.csv"
    path.write_text("date," + column + "\n" + "".join(f"{d.isoformat()},{v:.4f}\n" for d, v in zip(dates, values, strict=True)))
    return read_table(path, "t.csv")


def _daily_cycle(start, days, noise=0.0, seed=0):
    dates = [start + timedelta(days=i) for i in range(days)]
    doy = np.array([d.timetuple().tm_yday for d in dates])
    values = 20 - 8 * np.cos(2 * np.pi * (doy - 15) / 365.25) + np.random.default_rng(seed).normal(0, noise, days)
    return dates, values


def test_seasonal_cycle_alone_is_not_a_trend(tmp_path):
    # Exactly three years of a noise-free seasonal cycle: there is no trend at all.
    dates, values = _daily_cycle(date(2010, 1, 1), 365 * 3)
    a = analyze_metric(_table(tmp_path, dates, values), "temperature")
    assert a.trend.direction == "increasing"  # plain Mann–Kendall on every value is fooled by the cycle ...
    head = a.headline()
    assert head["method"] == "seasonalKendall" and head["direction"] == "no trend"  # ... the headline is not
    assert head["n"] == 36 and abs(head["slope"]) < 0.01


def test_report_and_dashboard_lead_with_seasonal_kendall(tmp_path):
    dates, values = _daily_cycle(date(2010, 1, 1), 365 * 3, noise=1.0, seed=4)
    t = _table(tmp_path, dates, values)
    md = table_report(t, "temperature")
    assert "no statistically significant monotonic trend (Seasonal Kendall test on 36 monthly means" in md
    assert "plain Mann–Kendall test on every value is not used" in md
    a = analyze_metric(t, "temperature")
    pub = a.public()
    assert pub["headline"]["method"] == "seasonalKendall"
    # The trend line is drawn with the headline slope: the intercept is the median of y − slope·t.
    resid = sorted(p["value"] - pub["headline"]["slope"] * decimal_year(p["time"]) for p in a.points)
    assert pub["trendIntercept"] == pytest.approx(float(np.median(resid)), abs=1e-6)


def test_known_trend_is_recovered(tmp_path):
    rng = np.random.default_rng(3)
    k = np.arange(360)
    dates = [date(1990 + i // 12, i % 12 + 1, 15) for i in k]
    values = 15 + 6 * np.sin(2 * np.pi * k / 12) + 0.03 * k / 12 + rng.normal(0, 0.5, 360)
    head = analyze_metric(_table(tmp_path, dates, values), "temperature").headline()
    assert head["method"] == "seasonalKendall" and head["direction"] == "increasing"
    assert head["slope"] == pytest.approx(0.03, abs=0.003) and head["p"] < 1e-6


def test_short_record_keeps_mann_kendall_with_its_caution(tmp_path):
    dates, values = _daily_cycle(date(2010, 1, 1), 300, noise=1.0)
    a = analyze_metric(_table(tmp_path, dates, values), "temperature")
    assert a.headline()["method"] == "mannKendall" and a.trend_caveat
    assert "**Caution:**" in table_report(_table(tmp_path, dates, values), "temperature")


def test_record_without_dates_has_no_headline(tmp_path):
    path = tmp_path / "n.csv"
    path.write_text("temperature\n" + "".join(f"{math.sin(i)}\n" for i in range(20)))
    a = analyze_metric(read_table(path, "n.csv"), "temperature")
    assert a.headline() is None
