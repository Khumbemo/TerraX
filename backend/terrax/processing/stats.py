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


#: Pairs held in memory at once by the Mann–Kendall and Theil–Sen computations. All n(n − 1)/2 pairs are still used;
#: they are visited in blocks, so a 30-year daily record (60 million pairs) needs tens of MB instead of about 3 GB.
PAIR_BLOCK = 2_000_000
#: Slopes collected for an exact sort once the search for the median has narrowed to this many.
SELECT_LIMIT = 1_000_000
#: Histogram bins per narrowing pass: 60 million slopes fall to about 1,000 per bin after one pass.
BINS = 65_536


def _pair_blocks(n: int):
    """Row ranges (i0, i1) such that the pairs (i, j > i) for i in [i0, i1) number about PAIR_BLOCK."""
    i0 = 0
    while i0 < n - 1:
        rows = max(1, PAIR_BLOCK // max(1, n - i0 - 1))
        yield i0, min(n - 1, i0 + rows)
        i0 += rows


def _block_pairs(xs: np.ndarray, ys: np.ndarray, i0: int, i1: int) -> tuple[np.ndarray, np.ndarray]:
    """dy and dx of every pair (i, j) with i0 ≤ i < i1 and j > i."""
    n = xs.size
    i = np.arange(i0, i1)[:, None]
    j = np.arange(i0 + 1, n)[None, :]
    keep = j > i
    dy = (ys[None, i0 + 1 :] - ys[i0:i1, None])[keep]
    dx = (xs[None, i0 + 1 :] - xs[i0:i1, None])[keep]
    return dy, dx


def _slope_chunks(xs: np.ndarray, ys: np.ndarray):
    for i0, i1 in _pair_blocks(xs.size):
        dy, dx = _block_pairs(xs, ys, i0, i1)
        ok = dx != 0
        yield dy[ok] / dx[ok]


def _middle(chunks, count: int, lo: float, hi: float) -> float:
    """Median of ``count`` values in [lo, hi] streamed by ``chunks()``, exactly: the value range is narrowed with
    histograms until the middle value(s) fall in a bin small enough to sort."""
    k = (count - 1) // 2  # 0-based rank of the lower middle value; the upper one is k + 1 when count is even
    want = 1 if count % 2 else 2
    below, n, closed = 0, count, True  # values below the range; values in it; whether hi itself is in it
    inside = lambda c: c[(c >= lo) & ((c <= hi) if closed else (c < hi))]
    while n > SELECT_LIMIT and hi > lo:
        edges = np.linspace(lo, hi, BINS + 1)
        hist = np.zeros(BINS, dtype=np.int64)
        for c in chunks():
            hist += np.histogram(inside(c), bins=edges)[0]  # numpy's last bin includes hi
        cum = np.cumsum(hist)
        bin_ = int(np.searchsorted(cum, k - below, side="right"))
        if hist[bin_] == n:
            # No narrowing (many tied values, or a range too fine for the bins): shrink to the values' own range.
            got = [(float(c.min()), float(c.max())) for c in map(inside, chunks()) if c.size]
            tight = (min(g[0] for g in got), max(g[1] for g in got), True)
            if tight == (lo, hi, closed):
                break  # values a rounding step apart that the bins cannot split: sort them as they are
            lo, hi, closed = tight
            continue
        below += int(cum[bin_ - 1]) if bin_ else 0
        n = int(hist[bin_])
        lo, hi = float(edges[bin_]), float(edges[bin_ + 1])
        closed = closed and bin_ == BINS - 1
    vals = np.full(n, lo) if not hi > lo else np.sort(np.concatenate([inside(c) for c in chunks()] or [np.empty(0)]))
    picked = [float(vals[k - below + i]) for i in range(want) if k - below + i < vals.size]
    if len(picked) < want:  # the upper middle value is the smallest value above this range
        above = lambda c: c[c > hi] if closed else c[c >= hi]
        picked.append(min(float(a.min()) for a in map(above, chunks()) if a.size))
    return sum(picked) / len(picked)


def trend_test(x: Sequence[float], y: Sequence[float], alpha: float = 0.05) -> Trend | None:
    """Mann–Kendall test (tie- and continuity-corrected) with Theil–Sen and OLS slopes.

    ``x`` should be in decimal years so slopes are per year. Assumes serially
    independent observations. Every pair of values is used, in blocks of PAIR_BLOCK, so memory stays bounded.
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
    s_int = 0
    m = 0  # pairs with distinct x, which give a slope
    lo, hi = math.inf, -math.inf
    for i0, i1 in _pair_blocks(n):
        dy, dx = _block_pairs(xs, ys, i0, i1)
        s_int += int(np.sign(dy).sum())
        ok = dx != 0
        if ok.any():
            sl = dy[ok] / dx[ok]
            m += sl.size
            lo, hi = min(lo, float(sl.min())), max(hi, float(sl.max()))
    s = float(s_int)
    sen = _middle(lambda: _slope_chunks(xs, ys), m, lo, hi) if m else 0.0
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
