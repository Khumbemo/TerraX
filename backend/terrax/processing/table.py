"""Reads CSV, TSV and XLSX tables into a typed dataset with a time axis."""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any, TypedDict

from .dates import TWO_DIGIT_YEAR, date_spacing, detect_day_month_order, digits_date, month_number, parse_date_cell, time_of_day
from .metrics import detect_metric, is_known_metric, tokenize

MAX_ROWS = 200_000
TIME_NAME = re.compile(r"date|time|year|day|period|month|timestamp", re.I)
NUMERIC = re.compile(r"^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$")
MISSING = re.compile(r"^(nan|na|n/a|null|none)$", re.I)
# Fill values that station, reanalysis and GIS exports write for missing data. No weather or index value takes them.
NODATA_CODES = (-9999.0, -9999.9, -999.0, -999.9, -99999.0, -32768.0)
# Quantities that cannot be negative, and relative humidity, which cannot exceed 100 %.
VALID_RANGE = {"precip": (0.0, math.inf), "et": (0.0, math.inf), "solar": (0.0, math.inf), "soilMoisture": (0.0, math.inf), "humidity": (0.0, 100.0)}
DECIMAL_COMMA = re.compile(r"^[-+]?(\d{1,3}(\.\d{3})+|\d+),\d+$")


class Column(TypedDict):
    name: str
    kind: str  # "number", "date" or "text"
    filled: int  # non-empty cells


@dataclass
class Table:
    filename: str
    format: str
    size_bytes: int
    columns: list[Column]
    rows: list[dict[str, Any]]
    time_column: str | None
    times: list[date | None] | None
    interval_days: float | None
    min_interval_days: float | None
    default_metric: str | None
    warnings: list[str] = field(default_factory=list)

    def numeric_columns(self) -> list[str]:
        return [c["name"] for c in self.columns if c["kind"] == "number" and c["name"] != self.time_column]

    def summary(self) -> dict:
        """What the UI needs to choose columns (no row data)."""
        return {
            "kind": "table", "filename": self.filename, "format": self.format, "sizeBytes": self.size_bytes,
            "columns": self.columns, "rowCount": len(self.rows), "timeColumn": self.time_column,
            "intervalDays": self.interval_days, "minIntervalDays": self.min_interval_days,
            "defaultMetric": self.default_metric, "numericColumns": self.numeric_columns(), "warnings": self.warnings,
        }


def _empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "") or (isinstance(v, float) and math.isnan(v))


def normalise_cell(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    if not s:
        return None
    if NUMERIC.match(s):
        return float(s)
    if MISSING.match(s):
        return None
    return s


def _unique_headers(raw: list[Any]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for i, h in enumerate(raw):
        name = f"column_{i + 1}" if _empty(h) else str(h).strip()
        c = seen.get(name, 0)
        seen[name] = c + 1
        out.append(f"{name}_{c + 1}" if c else name)
    return out


#: A day keeps a daily value only with at least this share of its expected readings, as months do for monthly totals.
DAY_COVERAGE = 0.8


def _sub_daily(times: list[date | None], clock: list[float | None]) -> float | None:
    """Hours between readings when the time column holds several readings a day, else None."""
    stamps = sorted({t.toordinal() * 24 + h for t, h in zip(times, clock, strict=True) if t is not None and h is not None})
    dated = sum(1 for t in times if t is not None)
    if not dated or len(stamps) < 0.8 * dated or len(stamps) <= len({t for t in times if t is not None}):
        return None
    gaps = sorted(b - a for a, b in pairwise(stamps))
    step = round(gaps[len(gaps) // 2], 6) if gaps else None  # hours; rounded off float noise from minutes and seconds
    return step if step and step < 24 else None


def _to_daily(rows: list[dict[str, Any]], times: list[date | None], clock: list[float | None], time_col: str, numeric_cols: list[Column],
              step: float, warnings: list[str]) -> tuple[list[dict[str, Any]], list[date | None]]:
    """Combine sub-daily readings into one row per day: rainfall summed, other quantities averaged."""
    per_day = max(1, round(24 / step))
    days: dict[date, list[dict[str, Any]]] = {}
    for r, t, h in zip(rows, times, clock, strict=True):
        if t is not None and h is not None:
            days.setdefault(t, []).append(r)
    summed = [c["name"] for c in numeric_cols if detect_metric(c["name"]) == "precip"]
    out: list[dict[str, Any]] = []
    short = dict.fromkeys((c["name"] for c in numeric_cols), 0)
    for d in sorted(days):
        row: dict[str, Any] = {time_col: d}
        for c in numeric_cols:
            vals = [x for r in days[d] if isinstance(x := r[c["name"]], float)]
            if len(vals) < DAY_COVERAGE * per_day:
                row[c["name"]] = None
                short[c["name"]] += 1
                continue
            row[c["name"]] = float(sum(vals)) if c["name"] in summed else float(sum(vals) / len(vals))
        out.append(row)
    for c in numeric_cols:
        c["filled"] = sum(1 for r in out if r[c["name"]] is not None)
    every = f"{step:g} hour{'' if step == 1 else 's'}" if step >= 1 else f"{step * 60:g} minutes"
    how = (f"rainfall ({', '.join(summed)}) summed and other columns averaged" if summed and len(summed) < len(numeric_cols)
           else "rainfall summed" if summed else "values averaged")
    msg = (f'"{time_col}" has readings every {every} ({per_day} a day by the most common spacing). They were combined into {len(out):,} daily values, '
           f"{how}, so the trend, monthly and rainfall statistics describe days. Days are the calendar days written in the file, without time-zone conversion.")
    incomplete = {k: v for k, v in short.items() if v}
    if incomplete:
        msg += " A day needs at least 80 % of its readings; " + "; ".join(f'"{k}" has {v} day{"" if v == 1 else "s"} left out' for k, v in incomplete.items()) + "."
    warnings.append(msg)
    unclocked = sum(1 for t, h in zip(times, clock, strict=True) if t is not None and h is None)
    if unclocked:
        warnings.append(f'{unclocked} row{"" if unclocked == 1 else "s"} in "{time_col}" had a date but no time of day and {"was" if unclocked == 1 else "were"} left out.')
    return out, [r[time_col] for r in out]


def decode_text(src: bytes) -> str:
    """Text from UTF-8, UTF-16 (Excel's "Unicode text") or, when it is neither, the Windows code page Excel saves plain CSV in."""
    if src[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return src.decode("utf-16", errors="replace")
    head = src[:2000]
    if head.count(0) > len(head) // 4:  # every other byte of plain text in UTF-16 is zero
        return src.decode("utf-16-le" if head[1::2].count(0) >= head[::2].count(0) else "utf-16-be", errors="replace")
    try:
        return src.decode("utf-8-sig")
    except UnicodeDecodeError:
        return src.decode("cp1252", errors="replace")


EXCEL_EXT = {".xlsx", ".xlsm", ".xls"}
#: The first bytes of a workbook from before Excel 2007.
OLD_EXCEL = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def is_workbook(path: Path) -> bool:
    """An Excel file by its name and content: programs also save plain text, and web pages, under the name .xls."""
    if path.suffix.lower() not in EXCEL_EXT:
        return False
    with open(path, "rb") as f:
        start = f.read(512)
    if start.startswith((b"PK", OLD_EXCEL)) or path.suffix.lower() != ".xls":
        return True
    if b"<" in start and re.search(rb"<(!doctype|html|table|\?xml)", start, re.I):
        raise ValueError(f"{path.name} is a web page saved under an Excel name. Open it in Excel, save it as .xlsx, and upload that.")
    return False


def _old_excel_sheets(path: Path) -> list[tuple[str, list[list[Any]]]]:
    import xlrd

    try:
        wb = xlrd.open_workbook(path, logfile=io.StringIO())
        kinds = {xlrd.XL_CELL_DATE: lambda v: xlrd.xldate_as_datetime(v, wb.datemode), xlrd.XL_CELL_BOOLEAN: bool, xlrd.XL_CELL_TEXT: str,
                 xlrd.XL_CELL_NUMBER: lambda v: int(v) if v.is_integer() else v}  # every number is stored with decimals
        return [(ws.name, [[kinds[c.ctype](c.value) if c.ctype in kinds else None for c in ws.row(i)] for i in range(ws.nrows)]) for ws in wb.sheets()]
    except Exception as err:
        if "encrypted" in str(err).lower():
            raise ValueError(f"{path.name} is protected by a password. Save a copy without one and upload that.") from None
        raise ValueError(f"{path.name} is incomplete or damaged. Open it in Excel, save it as .xlsx, and upload that.") from None


def excel_rows(path: Path) -> tuple[list[list[Any]], bool]:
    """The first worksheet's rows, and whether the workbook has others."""
    sheets, n = _sheets(path, 1)
    return sheets[0][1], n > 1


def _sheets(path: Path, most: int | None = None) -> tuple[list[tuple[str, list[list[Any]]]], int]:
    """The names and rows of a workbook's first `most` worksheets (all without it), and how many it has."""
    from openpyxl import load_workbook

    with open(path, "rb") as f:
        if f.read(8) == OLD_EXCEL:
            old = _old_excel_sheets(path)
            return old[:most], len(old)
    # A new workbook under the old name .xls: openpyxl refuses it by its name.
    wb = load_workbook(io.BytesIO(path.read_bytes()) if path.suffix.lower() == ".xls" else path, read_only=True, data_only=True)
    try:
        return [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets[:most]], len(wb.worksheets)
    finally:
        wb.close()


def text_rows(path: Path, is_header: Callable[[list[str]], bool]) -> list[list[str]]:
    """A table's rows as text, from a workbook's first worksheet or a delimited file. The delimiter is the one that splits a header
    row, one that `is_header` accepts, into the most columns."""
    return text_tables(path, is_header, 1)[0][1]


def text_tables(path: Path, is_header: Callable[[list[str]], bool], most: int | None = None) -> list[tuple[str, list[list[str]]]]:
    """The names and rows, as text, of a workbook's worksheets, or of the one table of a delimited file (see `text_rows`)."""
    if is_workbook(path):
        plain = lambda v: "" if v is None else str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
        return [(name, [[plain(v) for v in r] for r in rows]) for name, rows in _sheets(path, most)[0]]
    text = decode_text(path.read_bytes())
    best: list[list[str]] = []
    width = -1
    for d in ",;\t|":
        rows = list(csv.reader(io.StringIO(text), delimiter=d))
        w = max((len(r) for r in rows if is_header(r)), default=0)  # the widest: a sentence above the table can look like its header
        if w > width:
            best, width = rows, w
    return [("", best)]


#: The header is looked for in this many rows: station details above it are a few lines.
HEADER_SEARCH = 40


def _value_like(v: Any) -> bool:
    x = normalise_cell(v)
    return isinstance(x, (float, date)) or (isinstance(x, str) and parse_date_cell(x) is not None)


def _header_row(rows: list[list[Any]]) -> int:
    """The index of the header in non-empty rows. It is the first one, unless that is a line about the station, as weather services
    write above their tables: then a row of names further down heads a longer table, with a date or year column the first row lacks
    or with more columns. A line of words inside a table must never cut off the rows above it."""
    filled = lambda r: sum(not _empty(c) for c in r)
    timed = lambda r: any(isinstance(c, str) and TIME_NAME.search(c) for c in r)
    names = [i for i, r in enumerate(rows[:HEADER_SEARCH]) if filled(r) >= 2 and not any(_value_like(c) for c in r)]
    names = [i for i in names if i + 1 < len(rows) and any(_value_like(c) for c in rows[i + 1])]
    if not names:
        return 0
    ends = [*names[1:], len(rows)]
    best = max(zip(names, ends, strict=True), key=lambda b: b[1] - b[0])[0]
    if 0 in names:
        return best if timed(rows[best]) and not timed(rows[0]) else 0
    return best if timed(rows[best]) or filled(rows[0]) < filled(rows[best]) else 0


_YEAR, _MONTH = {"year", "yr", "yyyy"}, {"month", "mon", "mo", "mm"}
_DAY, _DOY = {"day", "dy", "dd"}, {"doy", "dayofyear"}


def _wide_months(filename: str, about: str, headers: list[str], body: list[list[Any]], warnings: list[str]) -> tuple[list[str], list[list[Any]]] | None:
    """A table with a row per year and a column per month as (date, value) rows, one value column per place; None for any other table."""
    months = {m: i for i, h in enumerate(headers) if (m := month_number(h))}
    year = next((i for i, h in enumerate(headers) if h.strip().lower() in _YEAR), None)
    if len(months) != 12 or year is None:
        return None
    cell = lambda r, i: normalise_cell(r[i]) if i < len(r) else None
    others = [i for i in range(len(headers)) if i != year and i not in months.values()]
    place = next((i for i in others if any(isinstance(cell(r, i), str) for r in body) and not any(isinstance(cell(r, i), float) for r in body)), None)
    source = next((s for s in (about, re.sub(r"\.[^.]+$", "", filename)) if is_known_metric(s)), None)
    metric = {"precip": "Rainfall", "airTemp": "Temperature", "humidity": "Relative humidity", "solar": "Solar radiation", "et": "Evapotranspiration",
              "soilMoisture": "Soil moisture", "lst": "LST", "ndvi": "NDVI", "evi": "EVI"}[detect_metric(source)] if source else "Monthly value"
    if source:
        warnings.append(f"The months' columns do not say what was measured; {metric.lower() if metric not in ('LST', 'NDVI', 'EVI') else metric} was taken from the "
                        f"{'lines above the table' if source == about else 'file name'}.")
    else:
        warnings.append("The file does not say what the monthly values are, so no unit or class is given. Name the quantity in the file name, for example kohima_rainfall.csv.")
    names: list[str] = []
    values: dict[date, dict[str, Any]] = {}
    out: list[tuple[date, str, Any]] = []
    for r in body:
        y = cell(r, year)
        if not isinstance(y, float) or not y.is_integer() or not 1000 <= y <= 3000:
            continue
        name = metric if place is None else f"{metric} ({cell(r, place) or 'unnamed'})"
        if name not in names:
            names.append(name)
        out += [(date(int(y), m, 1), name, cell(r, months[m])) for m in range(1, 13)]
    if not out:
        return None
    repeated = len(out) - len({(d, n) for d, n, _ in out})
    if repeated and place is None:
        warnings.append(f"{repeated // 12} year{'' if repeated == 12 else 's'} appear more than once; only the first row of each was used. Split several stations into separate files.")
    for d, n, v in out:
        values.setdefault(d, {}).setdefault(n, v)
    left = [headers[i] for i in others if i != place]
    warnings.append("The table has a row per year and a column per month; it was turned into one series of months" + (f" per “{headers[place]}”" if place is not None else "")
                    + (f". Left out: {', '.join(left)}." if left else "."))
    return ["Date", *names], [[d, *(values[d].get(n) for n in names)] for d in sorted(values)]


def _split_date(headers: list[str], rows: list[dict[str, Any]], warnings: list[str]) -> tuple[list[str], list[dict[str, Any]]]:
    """Year and month (and day), or year and day of the year, in columns of their own become one Date column."""
    find = lambda names: next((h for h in headers if h.strip().lower() in names), None)
    y, m, d, doy = find(_YEAR), find(_MONTH), find(_DAY), find(_DOY)
    if y is None or (m is None and doy is None):
        return headers, rows
    used = [y, m, *([d] if d else [])] if m else [y, doy]

    def when(r: dict[str, Any]) -> date | None:
        year = r[y]
        if not isinstance(year, float) or not year.is_integer() or not 1000 <= year <= 3000:
            return None
        if m is None:
            n = r[doy] if doy else None
            t = date(int(year), 1, 1) + timedelta(days=int(n) - 1) if isinstance(n, float) and n.is_integer() and 1 <= n <= 366 else None
            return t if t and t.year == year else None
        month, day = month_number(r[m]), r[d] if d else 1.0
        if month is None or not isinstance(day, float) or not day.is_integer():
            return None
        try:
            return date(int(year), month, int(day))
        except ValueError:
            return None

    times = [when(r) for r in rows]
    if sum(t is not None for t in times) < 0.8 * len(rows):
        return headers, rows
    name = "Date" if "Date" not in headers else "Date (from columns)"
    bad = sum(t is None for t in times)
    warnings.append(f"The columns {', '.join(f'“{u}”' for u in used)} were read together as the date."
                    + (f" {bad} row{'' if bad == 1 else 's'} without a valid date {'was' if bad == 1 else 'were'} left off the time axis." if bad else ""))
    keep = [h for h in headers if h not in used]
    return [name, *keep], [{name: t, **{h: r[h] for h in keep}} for t, r in zip(times, rows, strict=True)]


def build_table(filename: str, fmt_name: str, size: int, matrix: list[list[Any]]) -> Table:
    warnings: list[str] = []
    rows_raw = [r for r in matrix if any(not _empty(c) for c in r)]
    if len(rows_raw) < 2:
        raise ValueError("The file needs a header row and at least one data row.")
    top = _header_row(rows_raw)
    about = " ".join(str(c) for r in rows_raw[:top] for c in r if not _empty(c))
    if top:
        warnings.append(f"{top} line{'' if top == 1 else 's'} above the column names {'was' if top == 1 else 'were'} skipped: {about[:120]}{'…' if len(about) > 120 else ''}")
    width = max((i + 1 for r in rows_raw[top:] for i, c in enumerate(r) if not _empty(c)), default=0) if top else len(rows_raw[0])
    headers = _unique_headers([*rows_raw[top], *[None] * width][:width])
    body = rows_raw[top + 1 :]
    if wide := _wide_months(filename, about, headers, body, warnings):
        headers, body = wide
    if len(body) > MAX_ROWS:
        warnings.append(f"Only the first {MAX_ROWS:,} of {len(body):,} rows were loaded.")
        body = body[:MAX_ROWS]
    raw_headers = headers
    rows = [{h: normalise_cell(r[i] if i < len(r) else None) for i, h in enumerate(headers)} for r in body]
    for h in headers:
        codes = [r[h] for r in rows if isinstance(r[h], float) and r[h] in NODATA_CODES]
        if codes:
            for r in rows:
                if isinstance(r[h], float) and r[h] in NODATA_CODES:
                    r[h] = None
            shown = ", ".join(f"{c:g}" for c in sorted(set(codes)))
            warnings.append(f'{len(codes)} value{"" if len(codes) == 1 else "s"} of {shown} in "{h}" {"is" if len(codes) == 1 else "are"} a no-data code and {"was" if len(codes) == 1 else "were"} excluded.')

    if not any(sum(isinstance(r[h], date) or (isinstance(r[h], str) and parse_date_cell(r[h]) is not None) for r in rows) >= 0.8 * len(rows) for h in headers):
        headers, rows = _split_date(headers, rows, warnings)
        for h in headers:  # 202401 or 20240115 in a column named as a date
            found = [r[h] for r in rows if r[h] is not None]
            if TIME_NAME.search(h) or re.search(r"yyyy", h, re.I):
                if found and sum(digits_date(v) is not None for v in found) >= 0.8 * len(found):
                    for r in rows:
                        r[h] = digits_date(r[h]) or r[h]
    columns: list[Column] = []
    for name in headers:
        vals = [r[name] for r in rows if r[name] is not None]
        numeric = sum(1 for v in vals if isinstance(v, float))
        date_like = sum(1 for v in vals if isinstance(v, date) or (isinstance(v, str) and parse_date_cell(v) is not None))
        kind = "text"
        if vals and date_like / len(vals) >= 0.8:
            kind = "date"
        elif vals and numeric / len(vals) >= 0.8:
            kind = "number"
        columns.append({"name": name, "kind": kind, "filled": len(vals)})

    time_col = next((c["name"] for c in columns if c["kind"] == "date"), None)
    year_col = None
    if not time_col:
        year_col = next((c for c in columns if c["kind"] == "number" and "year" in tokenize(c["name"])), None)
        if year_col:
            time_col = year_col["name"]
    if not time_col:
        named = next((c for c in columns if TIME_NAME.search(c["name"])), None)
        if named:
            warnings.append(f'Column "{named["name"]}" looks like a date column, but most of its values could not be read as dates.')

    times = interval = min_interval = None
    if time_col:
        raw = [r[time_col] for r in rows]
        order, ambiguous = detect_day_month_order(raw)
        times = [parse_date_cell(v, order, bool(year_col)) for v in raw]
        at = raw_headers.index(time_col) if time_col in raw_headers else None
        clock = [time_of_day(r[at] if at is not None and at < len(r) else None) for r in body]
        short = sum(1 for v in raw if isinstance(v, str) and TWO_DIGIT_YEAR.match(v.strip()))
        if short:
            years = [t.year for t in times if t]
            warnings.append(f'Dates in "{time_col}" have two-digit years; they were read as {min(years)} to {max(years)} (30–99 as 1930–1999, 00–29 as 2000–2029).')
        sub_daily = _sub_daily(times, clock)
        bad = sum(1 for t, v in zip(times, raw, strict=True) if t is None and v is not None)
        if bad:
            warnings.append(f'{bad} value{"" if bad == 1 else "s"} in "{time_col}" are not valid calendar dates and were left off the time axis.')
        if ambiguous and any(isinstance(v, str) and re.match(r"^\d{1,2}[-/.]\d{1,2}[-/.]\d{4}$", v.strip()) for v in raw):
            warnings.append(f'Dates in "{time_col}" could be day-first or month-first; they were read as day-month-year.')
        dated = [t for t in times if t]
        dup = len(dated) - len(set(dated))
        if dup and not sub_daily:
            warnings.append(f'{dup} row{" has" if dup == 1 else "s have"} the same date as an earlier row in "{time_col}". Check for repeated records; '
                            "several stations or variables in one column should be split into separate columns.")
        sp = date_spacing(times)
        interval, min_interval = (sp if sp else (None, None))
        prev = None
        for t in times:
            if t and prev and t < prev:
                warnings.append("Rows are not in time order; charts plot them in time order.")
                break
            if t:
                prev = t
    else:
        warnings.append("No date or time column was found, so rows are plotted in file order and trend tests are unavailable.")

    numeric_cols = [c for c in columns if c["kind"] == "number" and c["name"] != time_col]
    for c in numeric_cols:
        relative = {"anomaly", "anom", "change", "diff", "difference", "delta", "departure", "deviation", "trend", "spi", "spei", "z", "zscore"} & set(tokenize(c["name"]))
        lo, hi = (-math.inf, math.inf) if relative else VALID_RANGE.get(detect_metric(c["name"]), (-math.inf, math.inf))
        bad_rows = [r for r in rows if isinstance(r[c["name"]], float) and not lo <= r[c["name"]] <= hi]
        if bad_rows:
            for r in bad_rows:
                r[c["name"]] = None
            c["filled"] -= len(bad_rows)
            limit = "negative" if hi == math.inf else f"outside {lo:g}–{hi:g}"
            warnings.append(f'{len(bad_rows)} value{"" if len(bad_rows) == 1 else "s"} in "{c["name"]}" {"is" if len(bad_rows) == 1 else "are"} {limit}, which is impossible for this quantity, and {"was" if len(bad_rows) == 1 else "were"} excluded. Check the data.')
    if time_col and times and sub_daily:
        rows, times = _to_daily(rows, times, clock, time_col, numeric_cols, sub_daily, warnings)
        sp = date_spacing(times)
        interval, min_interval = (sp if sp else (None, None))
    if not numeric_cols:
        warnings.append("No numeric columns were found to analyse.")
    id_like = lambda n: any(t in ("id", "fid", "index") for t in tokenize(n))
    default = next((c["name"] for c in numeric_cols if is_known_metric(c["name"])), None) or next((c["name"] for c in numeric_cols if not id_like(c["name"])), None) or (numeric_cols[0]["name"] if numeric_cols else None)
    for c in numeric_cols:
        missing = len(rows) - c["filled"]
        if missing > 0:
            warnings.append(f'"{c["name"]}" has {missing} empty, non-numeric or excluded value{"" if missing == 1 else "s"}; they are left out of the statistics.')
    return Table(filename, fmt_name, size, columns, rows, time_col, times, interval, min_interval, default, warnings)


def read_table(path: Path, filename: str | None = None) -> Table:
    filename = filename or path.name
    size = path.stat().st_size
    ext = path.suffix.lower()
    if is_workbook(path):
        sheet, more = excel_rows(path)
        t = build_table(filename, "XLS" if ext == ".xls" else "XLSX", size, sheet)
        if more:
            t.warnings.append("Only the first worksheet was read.")
        return t
    text = decode_text(path.read_bytes())
    delimiter = "\t" if ext == ".tsv" or (ext != ".csv" and text.count("\t") > text.count(",")) else None
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(text[:20000], delimiters=",;|\t").delimiter
        except csv.Error:
            delimiter = ","
    matrix = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if delimiter != ",":
        # Semicolon- or tab-separated exports from European locales write decimals with a comma (and may group thousands with dots).
        matrix = [[c.strip().replace(".", "").replace(",", ".") if DECIMAL_COMMA.match(c.strip()) else c for c in r] for r in matrix]
    kept = [r for r in matrix if any(not _empty(c) for c in r)]
    widths = [len(r) for r in kept[_header_row(kept) :]]
    t = build_table(filename, "TSV" if delimiter == "\t" else "CSV", size, matrix)
    if widths:
        bad = sum(1 for w in widths[1:] if w != widths[0])
        if bad:
            t.warnings.insert(0, f"{bad} row{' was' if bad == 1 else 's were'} malformed (a different number of fields from the header).")
    return t
