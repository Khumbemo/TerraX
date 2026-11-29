"""Station exports: no-data codes, European number formats and impossible values."""

from __future__ import annotations

from pathlib import Path

import pytest

from terrax.processing.table import read_table


def _table(tmp_path: Path, name: str, text: str):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return read_table(p)


def test_no_data_codes_are_excluded(tmp_path):
    t = _table(tmp_path, "t.csv", "date,temp\n2020-01-01,20\n2020-01-02,-9999\n2020-01-03,21\n2020-01-04,-999.9\n")
    assert [r["temp"] for r in t.rows] == [20.0, None, 21.0, None]
    assert any('2 values of -9999, -999.9 in "temp" are a no-data code' in w for w in t.warnings)


def test_semicolon_files_with_decimal_commas(tmp_path):
    t = _table(tmp_path, "f.csv", "date;rain\n2020-01-01;1,5\n2020-01-02;1.234,5\n2020-01-03;0\n")
    assert t.numeric_columns() == ["rain"] and [r["rain"] for r in t.rows] == [1.5, 1234.5, 0.0]


def test_a_comma_file_keeps_its_commas_as_separators(tmp_path):
    t = _table(tmp_path, "c.csv", 'date,rain\n2020-01-01,"1,5"\n2020-01-02,2\n2020-01-03,3\n')
    assert t.rows[0]["rain"] == "1,5"  # ambiguous in a comma-separated file: not guessed


@pytest.mark.parametrize(("col", "values", "kept", "phrase"), [
    ("precipitation_mm", "5,-3,2,0", [5.0, None, 2.0, 0.0], "negative"),
    ("humidity", "50,101,-1,99", [50.0, None, None, 99.0], "outside 0–100"),
])
def test_impossible_values_are_excluded(tmp_path, col, values, kept, phrase):
    rows = "\n".join(f"2020-01-0{i + 1},{v}" for i, v in enumerate(values.split(",")))
    t = _table(tmp_path, "x.csv", f"date,{col}\n{rows}\n")
    assert [r[col] for r in t.rows] == kept
    assert any(phrase in w and "impossible" in w for w in t.warnings)


def test_anomalies_may_be_negative(tmp_path):
    t = _table(tmp_path, "a.csv", "date,rain_anomaly\n2020-01-01,-5\n2020-01-02,3\n")
    assert t.rows[0]["rain_anomaly"] == -5.0 and not any("impossible" in w for w in t.warnings)


def test_repeated_dates_are_flagged(tmp_path):
    t = _table(tmp_path, "d.csv", "date,rain\n2020-01-01,1\n2020-01-01,2\n2020-01-02,3\n")
    assert any("1 row has the same date as an earlier row" in w for w in t.warnings)


def test_anomalies_are_not_ranked_from_two_years():
    from terrax.processing.climate import MonthValue, monthly_anomalies

    mv = lambda y, m, v: MonthValue(year=y, month=m, value=v, n=1, coverage=1.0)
    # Two years of each month always give z = ±1/√2, whatever the data: not worth ranking.
    two = [mv(y, m, float(m + (y - 2014) * 0.3)) for y in (2014, 2015) for m in range(12)]
    assert all(r["z"] is None for r in monthly_anomalies(two)["rows"])
    six = [mv(y, m, float(m + y % 3)) for y in range(2010, 2016) for m in range(12)]
    assert all(r["z"] is not None for r in monthly_anomalies(six)["rows"])


def test_land_cover_colours_follow_the_cover():
    from terrax.processing.landcover import class_colours

    c = class_colours(["Water", "Bare soil or built-up", "Dense vegetation", "Dense vegetation", "Class 5"], [-0.3, 0.15, 0.62, 0.77, None])
    assert c[0] == "#1f5fa8" and c[1] == "#a0522d"
    assert c[3] == "#14532d" and c[2] == "#1e7b3c"  # the greener cluster gets the darker green
    assert len(set(c)) == 5
