"""Descriptive statistics and trend tests shared by the tools."""

from __future__ import annotations

import math
import threading
from collections.abc import Sequence
from dataclasses import asdict, dataclass

import numpy as np
from scipy.stats import norm


def quantile_sorted(sorted_values: Sequence[float] | np.ndarray, p: float) -> float:
    """Linear-interpolated quantile of an ascending array (Hyndman–Fan type 7, R's default)."""
    a = np.asarray(sorted_values, dtype=float)
    if a.size == 0:
        return math.nan
    h = (a.size - 1) * p
    lo, hi = math.floor(h), math.ceil(h)
    return float(a[lo] + (h - lo) * (a[hi] - a[lo]))


@dataclass
class Summary:
    n: int
    mean: float
    sd: float
    min: float
    max: float
    median: float
    q1: float
    q3: float

    def dict(self) -> dict:
        return asdict(self)


def summarize(values: Sequence[float] | np.ndarray) -> Summary | None:
    """n, mean, sample SD, range and quartiles of finite values; None when empty."""
    a = np.asarray(values, dtype=float)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return None
    s = np.sort(a)
    return Summary(
        n=int(a.size),
        mean=float(a.mean()),
        sd=float(a.std(ddof=1)) if a.size > 1 else 0.0,
        min=float(s[0]),
        max=float(s[-1]),
        median=quantile_sorted(s, 0.5),
        q1=quantile_sorted(s, 0.25),
        q3=quantile_sorted(s, 0.75),
    )


def histogram(values: np.ndarray, vmin: float, vmax: float, bins: int = 30) -> list[dict]:
    a = np.asarray(values, dtype=float)
    a = a[np.isfinite(a)]
    if a.size == 0 or not (math.isfinite(vmin) and math.isfinite(vmax)):
        return []
    if vmin == vmax:
        return [{"x0": vmin, "x1": vmax, "count": int(a.size)}]
    width = (vmax - vmin) / bins
    idx = np.minimum(bins - 1, np.floor((a - vmin) / width).astype(int))
    counts = np.bincount(idx, minlength=bins)
    return [{"x0": vmin + i * width, "x1": vmin + (i + 1) * width, "count": int(counts[i])} for i in range(bins)]


def normal_cdf(z: float) -> float:
    return float(norm.cdf(z))


@dataclass
class Trend:
    n: int
    ols_slope: float
    sen_slope: float
    s: float
    z: float
    p: float
    direction: str

    def dict(self) -> dict:
        d = asdict(self)
        return {"n": d["n"], "olsSlope": d["ols_slope"], "senSlope": d["sen_slope"], "s": d["s"], "z": d["z"], "p": d["p"], "direction": d["direction"]}


#: Up to this many values, every pair is held in memory at once; a longer series goes through the compiled loops.
ALL_AT_ONCE = 1_000


def _pairs(xs: np.ndarray, ys: np.ndarray) -> tuple[int, float]:
    """Mann–Kendall S and the median slope of all n(n − 1)/2 pairs (xs in ascending order)."""
    if xs.size > ALL_AT_ONCE:
        from . import pairs  # loads the compiler, which short tables do without

        s, m, low, high = pairs.signs(xs, ys)
        return s, pairs.median_slope(xs, ys, m, low, high) if m else 0.0
    i, j = np.triu_indices(xs.size, k=1)
    dy, dx = ys[j] - ys[i], xs[j] - xs[i]
    ok = dx != 0
    return int(np.sign(dy).sum()), float(np.median(dy[ok] / dx[ok])) if ok.any() else 0.0


def trend_test(x: Sequence[float], y: Sequence[float], alpha: float = 0.05) -> Trend | None:
    """Mann–Kendall test (tie- and continuity-corrected) with Theil–Sen and OLS slopes.

    ``x`` should be in decimal years so slopes are per year. Assumes serially
    independent observations. Every pair of values is used, however long the series.
    """
    xa = np.asarray(x, dtype=float)
    ya = np.asarray(y, dtype=float)
    n = min(xa.size, ya.size)
    if n < 4:
        return None
    xa, ya = xa[:n], ya[:n]
    mx, my = xa.mean(), ya.mean()
    sxx = float(((xa - mx) ** 2).sum())
    ols = float(((xa - mx) * (ya - my)).sum() / sxx) if sxx > 0 else 0.0
    order = np.argsort(xa, kind="stable")
    xs, ys = xa[order], ya[order]
    s_int, sen = _pairs(xs, ys)
    s, sen = float(s_int), sen + 0.0  # + 0.0: never "-0"
    _, counts = np.unique(ys, return_counts=True)
    t = counts[counts > 1].astype(float)
    var_s = (n * (n - 1) * (2 * n + 5) - float((t * (t - 1) * (2 * t + 5)).sum())) / 18
    if var_s > 0:
        z = (s - 1) / math.sqrt(var_s) if s > 0 else (s + 1) / math.sqrt(var_s) if s < 0 else 0.0
    else:
        z = 0.0
    p = 2 * (1 - normal_cdf(abs(z)))
    direction = ("increasing" if s > 0 else "decreasing") if p < alpha else "no trend"
    return Trend(n=n, ols_slope=ols, sen_slope=sen, s=s, z=z, p=p, direction=direction)


def sample_indices(length: int, max_points: int) -> list[int]:
    if length <= max_points:
        return list(range(length))
    step = (length - 1) / (max_points - 1)
    return [round(i * step) for i in range(max_points)]


def fmt(v: float | None, sig: int = 4) -> str:
    """A number to `sig` significant figures for reports (thousands with separators)."""
    if v is None or not isinstance(v, (int, float, np.floating, np.integer)) or not math.isfinite(float(v)):
        return "—"
    v = float(v)
    a = abs(v)
    if a != 0 and (a >= 1e7 or a < 1e-4):
        return f"{v:.2e}".replace("e+0", "e+").replace("e-0", "e-")
    if a >= 1000:
        r = round(v, 1)
        return f"{r:,.1f}".rstrip("0").rstrip(".")
    out = float(f"{v:.{sig}g}")
    return str(int(out)) if out.is_integer() else repr(out)


def fmt_p(p: float) -> str:
    if p is None or not math.isfinite(p):
        return "—"
    return "< 0.001" if p < 0.001 else f"{p:.3f}"


def thousands(n: int | float) -> str:
    return f"{int(n):,}"


# ── Large arrays (strip processing) ───────────────────────────────────────────

class ValueBuffer:
    """Values gathered strip by strip (from several threads) into one preallocated buffer."""

    def __init__(self, cells: int, dtype: type = np.float32):
        self.buf: np.ndarray = np.empty(cells, dtype=dtype)
        self.n = 0
        self.lock = threading.Lock()

    def add(self, v: np.ndarray) -> None:
        with self.lock:
            self.buf[self.n : self.n + v.size] = v
            self.n += v.size

    @property
    def values(self) -> np.ndarray:
        return self.buf[: self.n]


def summarize_large(vals: np.ndarray) -> Summary | None:
    """summarize() for a large array without float64 copies or a full sort of the whole of it.

    Quartiles are exact (type 7 on the selected order statistics); the mean and
    SD use float64 sums over blocks, equal to summarize() up to rounding.
    """
    n = int(vals.size)
    if not n:
        return None
    step = 4_000_000
    total = sum(float(vals[i : i + step].astype(np.float64).sum()) for i in range(0, n, step))
    mean = total / n
    ss = sum(float(((vals[i : i + step].astype(np.float64) - mean) ** 2).sum()) for i in range(0, n, step))
    ks = sorted({k for p in (0.25, 0.5, 0.75) for k in (math.floor((n - 1) * p), math.ceil((n - 1) * p))} | {0, n - 1})
    part = np.partition(vals, ks)

    def q(p: float) -> float:
        h = (n - 1) * p
        lo, hi = math.floor(h), math.ceil(h)
        a, b = float(part[lo]), float(part[hi])
        return a + (h - lo) * (b - a)

    return Summary(n=n, mean=mean, sd=math.sqrt(ss / (n - 1)) if n > 1 else 0.0, min=float(part[0]), max=float(part[-1]), median=q(0.5), q1=q(0.25), q3=q(0.75))


def histogram_large(vals: np.ndarray, vmin: float, vmax: float, bins: int = 30) -> list[dict]:
    """histogram() counted in blocks."""
    if vals.size == 0 or not (math.isfinite(vmin) and math.isfinite(vmax)):
        return []
    if vmin == vmax:
        return [{"x0": vmin, "x1": vmax, "count": int(vals.size)}]
    width = (vmax - vmin) / bins
    counts = np.zeros(bins, dtype=np.int64)
    for i in range(0, vals.size, 4_000_000):
        a = vals[i : i + 4_000_000].astype(np.float64)
        counts += np.bincount(np.minimum(bins - 1, np.floor((a - vmin) / width).astype(int)), minlength=bins)
    return [{"x0": vmin + i * width, "x1": vmin + (i + 1) * width, "count": int(counts[i])} for i in range(bins)]
