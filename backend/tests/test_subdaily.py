"""Hourly and other sub-daily readings are combined into daily values before the analysis."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from terrax.processing.dates import time_of_day
from terrax.processing.report import table_report
from terrax.processing.table import read_table


def _hourly(path, days=40):
    lines = ["time,rain_mm,temperature"]
    for i in range(24 * days):
        t = datetime(2020, 1, 1) + timedelta(hours=i)
        if t.day == 20 and t.hour >= 12:
            continue  # half of 20 January is missing
        rain = 5.0 if t.day == 10 and t.hour in (3, 4, 5) else 0.06
        lines.append(f"{t.isoformat(sep=' ')},{rain},{10 + t.hour % 12}")
    path.write_text("\n".join(lines) + "\n")
    return read_table(path, path.name)


def test_hourly_readings_become_daily_values(tmp_path):
    t = _hourly(tmp_path / "h.csv")
    assert len(t.rows) == 40 and t.interval_days == 1
    day10 = next(r for r in t.rows if r["time"] == date(2020, 1, 10))
    assert day10["rain_mm"] == pytest.approx(3 * 5 + 21 * 0.06)  # rainfall is summed over the day
    assert day10["temperature"] == pytest.approx(15.5)  # other quantities are averaged
    day20 = next(r for r in t.rows if r["time"] == date(2020, 1, 20))
    assert day20["rain_mm"] is None and day20["temperature"] is None  # 12 of 24 readings: under 80 %
    assert any("readings every 1 hour (24 a day" in w and "rainfall (rain_mm) summed" in w for w in t.warnings)
    assert not any("same date as an earlier row" in w for w in t.warnings)


def test_rainfall_indices_describe_days(tmp_path):
    md = table_report(_hourly(tmp_path / "h.csv"), "rain_mm")
    # Every other day totals 24 × 0.06 = 1.44 mm, below the 2.5 mm rainy-day threshold. The missing day breaks the
    # spells, so the longest dry spell is 21–40 January.
    assert "| Rainy days (≥ 2.5 mm, IMD definition) | 1 of 39 recorded days |" in md
    assert "| Longest dry spell (consecutive days < 2.5 mm) | 20 days |" in md


def test_spreadsheet_date_times_keep_their_clock(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["timestamp", "precipitation", "rh"])
    for i in range(24 * 6 * 3):
        ws.append([datetime(2021, 6, 1) + timedelta(minutes=10 * i), 0.1, 80.0])
    wb.save(tmp_path / "ten.xlsx")
    t = read_table(tmp_path / "ten.xlsx", "ten.xlsx")
    assert [r["precipitation"] for r in t.rows] == pytest.approx([14.4] * 3)  # 144 readings of 0.1 mm a day
    assert [r["rh"] for r in t.rows] == pytest.approx([80.0] * 3)
    assert "readings every 10 minutes (144 a day" in t.warnings[0]


def test_daily_file_with_midnight_times_is_unchanged(tmp_path):
    p = tmp_path / "d.csv"
    p.write_text("date,temperature\n" + "".join(f"{(datetime(2020, 1, 1) + timedelta(days=i)).isoformat()},{i}\n" for i in range(30)))
    t = read_table(p, "d.csv")
    assert len(t.rows) == 30 and t.warnings == []


@pytest.mark.parametrize(
    ("cell", "hours"),
    [
        ("2020-01-02 13:30", 13.5),
        ("2020-01-02T00:00:00Z", 0.0),
        ("2020-1-2 7:05:30", 7 + 5 / 60 + 30 / 3600),
        (datetime(2020, 1, 2, 6, 45), 6.75),
        ("2020-01-02", None),
        ("2020-01-02 25:00", None),
        (3.5, None),
    ],
)
def test_time_of_day(cell, hours):
    assert time_of_day(cell) == (pytest.approx(hours) if hours is not None else None)
