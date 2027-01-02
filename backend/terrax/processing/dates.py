"""Date parsing for tabular time series (UTC calendar dates)."""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from itertools import pairwise
from typing import Any

ISO = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T\s].*)?$")
YEAR_MONTH = re.compile(r"^(\d{4})[-/.](\d{1,2})$")
YEAR_DOY = re.compile(r"^(\d{4})[-.]?(\d{3})$")
YEAR_ONLY = re.compile(r"^(\d{4})$")
SHORT_FIRST = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")
_NAME = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august|september|october|november|december)\.?"
MONTH_YEAR = re.compile(rf"^{_NAME}[-/., ']+(\d{{4}}|\d{{2}})$", re.I)
YEAR_NAME = re.compile(rf"^(\d{{4}})[-/., ]*{_NAME}$", re.I)
DAY_NAME_YEAR = re.compile(rf"^(\d{{1,2}})[-/., ]*{_NAME}[-/., ']*(\d{{4}}|\d{{2}})$", re.I)
NAME_DAY_YEAR = re.compile(rf"^{_NAME}[-/. ]*(\d{{1,2}})(?:,\s*|\s+)(\d{{4}})$", re.I)
TWO_DIGIT_YEAR = re.compile(rf"^(?:\d{{1,2}}[-/., ]*)?{_NAME}[-/., ']+\d{{2}}$", re.I)
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _utc(year: int, month: int, day: int) -> date | None:
    if month < 1 or month > 12 or day < 1 or day > days_in_month(year, month):
        return None
    return date(year, month, day)


def month_number(v: Any) -> int | None:
    """1–12 from a number or an English month name ("Jan", "january")."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(v) if v in range(1, 13) else None
    if isinstance(v, str) and re.fullmatch(_NAME, v.strip(), re.I):
        return MONTHS.index(v.strip()[:3].title()) + 1
    return None


def _year(s: str) -> int:
    """A year as written; two digits as spreadsheets read them: 00–29 are 2000–2029, 30–99 are 1930–1999."""
    return int(s) if len(s) == 4 else int(s) + (2000 if int(s) < 30 else 1900)


def digits_date(v: Any) -> date | None:
    """The date in a whole number written yyyymm or yyyymmdd, between 1800 and 2199."""
    if not isinstance(v, (int, float)) or isinstance(v, bool) or v != int(v):
        return None
    s = str(int(v))
    if len(s) not in (6, 8) or not 1800 <= int(s[:4]) < 2200:
        return None
    return _utc(int(s[:4]), int(s[4:6]), int(s[6:]) if len(s) == 8 else 1)


def detect_day_month_order(values: Iterable[Any]) -> tuple[str, bool]:
    """'DMY' or 'MDY' for dd-mm-yyyy style values, and whether the choice was ambiguous."""
    first = second = False
    for v in values:
        if not isinstance(v, str):
            continue
        m = SHORT_FIRST.match(v.strip())
        if not m:
            continue
        first |= int(m.group(1)) > 12
        second |= int(m.group(2)) > 12
    if first:
        return "DMY", False
    if second:
        return "MDY", False
    return "DMY", True


def parse_date_cell(value: Any, order: str = "DMY", year_column: bool = False) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if year_column and float(value).is_integer() and 1000 <= value <= 3000:
            return date(int(value), 1, 1)
        return None
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if m := ISO.match(s):
        return _utc(int(m[1]), int(m[2]), int(m[3]))
    if m := SHORT_FIRST.match(s):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        return _utc(y, b, a) if order == "DMY" else _utc(y, a, b)
    if m := YEAR_DOY.match(s):
        year, doy = int(m[1]), int(m[2])
        if doy < 1 or doy > (366 if calendar.isleap(year) else 365):
            return None
        return date(year, 1, 1) + timedelta(days=doy - 1)
    if m := YEAR_MONTH.match(s):
        return _utc(int(m[1]), int(m[2]), 1)
    if m := YEAR_ONLY.match(s):
        return _utc(int(m[1]), 1, 1)
    if m := MONTH_YEAR.match(s):
        return _utc(_year(m[2]), month_number(m[1]) or 0, 1)
    if m := YEAR_NAME.match(s):
        return _utc(int(m[1]), month_number(m[2]) or 0, 1)
    if m := DAY_NAME_YEAR.match(s):
        return _utc(_year(m[3]), month_number(m[2]) or 0, int(m[1]))
    if m := NAME_DAY_YEAR.match(s):
        return _utc(int(m[3]), month_number(m[1]) or 0, int(m[2]))
    return None


CLOCK = re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}[T\s]+(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?")


def time_of_day(value: Any) -> float | None:
    """Hours since midnight of a date-time cell (an ISO date followed by a clock time, or a spreadsheet date-time),
    or None when the cell has no time of day. Any time-zone suffix is ignored: days are the days written in the file."""
    if isinstance(value, datetime):
        return value.hour + value.minute / 60 + value.second / 3600
    if not isinstance(value, str):
        return None
    m = CLOCK.match(value.strip())
    if not m:
        return None
    h, mi, sec = int(m[1]), int(m[2]), float(m[3] or 0)
    return h + mi / 60 + sec / 3600 if h < 24 and mi < 60 and sec < 60 else None


def decimal_year(d: date) -> float:
    start = date(d.year, 1, 1)
    end = date(d.year + 1, 1, 1)
    return d.year + (d - start).days / (end - start).days


def format_date(d: date | None) -> str:
    return d.isoformat() if d else "—"


def date_spacing(dates: Iterable[date | None]) -> tuple[float, float] | None:
    """(median, min) gap in days between consecutive distinct dates, or None."""
    t = sorted({d.toordinal() for d in dates if d is not None})
    gaps = sorted(b - a for a, b in pairwise(t))
    if not gaps:
        return None
    mid = len(gaps) // 2
    median = gaps[mid] if len(gaps) % 2 else (gaps[mid - 1] + gaps[mid]) / 2
    return float(median), float(gaps[0])


#: A number with a unit is a size, not a day: 250m in NDVI_2019_250m.tif, and 250_m. After a space or line only a length counts:
#: cover_2020_075_pct.tif is the percentage on day 75.
_ATTACHED = r"(?!(?:m|km|cm|mm|ft|px|pix|pixels?|ha|dpi|pct|percent)(?![a-z\d]))"
_APART = r"(?![-_ ](?:m|km|cm|mm)(?![a-z\d]))"


def date_from_filename(name: str) -> date | None:
    """2024-03-15, 2024_03_15, 20240315 or 2024-075 (day of year) in a file name. A pixel size after a year (2019_250m) is no day."""
    s = re.sub(r"\.[^.]+$", "", name)
    m = re.search(r"(?:^|[^\d])((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?!\d)" + _ATTACHED, s, re.I)
    if m and (d := _utc(int(m[1]), int(m[2]), int(m[3]))):
        return d
    m = re.search(r"(?:^|[^\d])((?:19|20)\d{2})[-_]?(\d{3})(?!\d)" + _ATTACHED + _APART, s, re.I)
    if m and 1 <= int(m[2]) <= 366:
        return date(int(m[1]), 1, 1) + timedelta(days=int(m[2]) - 1)
    return None
