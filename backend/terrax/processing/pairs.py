"""Compiled loops over every pair of values of a long dated series: the Mann–Kendall S and the exact Theil–Sen slope.

``xs`` is in ascending order. A pair with the same x has no slope.
"""

from __future__ import annotations

import math

import numpy as np
from numba import njit

#: Slopes sorted at once, when the search for the middle one has narrowed to this many.
SORT_LIMIT = 1_000_000
#: Pairs drawn to choose where to narrow. The draw only sets how fast the search goes: every pair is counted.
DRAWS = 200_000


@njit(cache=True, nogil=True, error_model="numpy")
def signs(xs, ys):
    """Mann–Kendall S, the number of pairs that have a slope, and how many slopes are −∞ and +∞ (too large for a
    number)."""
    s = m = low = high = 0
    for i in range(xs.size - 1):
        for j in range(i + 1, xs.size):
            dy, dx = ys[j] - ys[i], xs[j] - xs[i]
            s += int(dy > 0) - int(dy < 0)
            if dx != 0:
                v = dy / dx
                m += 1
                low += int(v == -np.inf)
                high += int(v == np.inf)
    return s, m, low, high


@njit(cache=True, nogil=True, error_model="numpy")
def _count(xs, ys, lo, p, q, hi):
    """Slopes strictly between lo and hi: below p, at p, between p and q, and at q when it is above p."""
    below = at_p = between = at_q = 0
    for i in range(xs.size - 1):
        for j in range(i + 1, xs.size):
            v = (ys[j] - ys[i]) / (xs[j] - xs[i])
            below += int((v > lo) & (v < p))
            at_p += int(v == p)
            between += int((v > p) & (v < q))
            at_q += int((v == q) & (q > p))
    return below, at_p, between, at_q


@njit(cache=True, nogil=True, error_model="numpy")
def _collect(xs, ys, lo, hi, out):
    """Fills ``out`` with the slopes strictly between lo and hi."""
    c = 0
    for i in range(xs.size - 1):
        for j in range(i + 1, xs.size):
            v = (ys[j] - ys[i]) / (xs[j] - xs[i])
            if v > lo and v < hi and c < out.size:
                out[c] = v
                c += 1


@njit(cache=True, nogil=True, error_model="numpy")
def _next_above(xs, ys, p):
    """The smallest slope above p."""
    best = np.inf
    for i in range(xs.size - 1):
        for j in range(i + 1, xs.size):
            v = (ys[j] - ys[i]) / (xs[j] - xs[i])
            if v > p and v < best:
                best = v
    return best


def _pivots(xs, ys, lo: float, hi: float, share: float, rng) -> tuple[float, float]:
    """Two of the slopes strictly between lo and hi, just below and just above the one at ``share`` of their order."""
    for _ in range(100):  # one draw nearly always does
        i, j = rng.integers(0, xs.size, (2, DRAWS))
        apart = xs[i] != xs[j]
        v = (ys[j] - ys[i])[apart] / (xs[j] - xs[i])[apart]
        v = np.sort(v[(v > lo) & (v < hi)])
        if v.size:
            break
    else:
        raise ValueError("The trend of this series could not be computed.")
    margin = 4 * math.sqrt(share * (1 - share) * v.size)  # four standard errors of the drawn rank
    last = v.size - 1
    return float(v[max(0, int(share * last - margin))]), float(v[min(last, int(share * last + margin) + 1)])


def median_slope(xs: np.ndarray, ys: np.ndarray, m: int, low: int, high: int) -> float:
    """The exact median of the m slopes, of which ``low`` are −∞ and ``high`` +∞. They never exist all at once: the
    range that holds the middle one is narrowed between slopes of the series itself, so ties cannot stall it, until
    what is left can be sorted."""
    rng = np.random.default_rng(0)
    k = (m - 1) // 2  # rank of the middle slope, from 0; the mean of ranks k and k + 1 when m is even
    lo, hi = -math.inf, math.inf
    before, n = low, m - low - high  # slopes at or below lo; slopes strictly between lo and hi
    if not before <= k < before + n:
        return lo if k < before else hi
    while n > SORT_LIMIT:
        p, q = _pivots(xs, ys, lo, hi, (k - before) / n, rng)
        below, at_p, between, at_q = _count(xs, ys, lo, p, q, hi)
        above = n - below - at_p - between - at_q
        for a, b, size in ((lo, p, below), (p, p, at_p), (p, q, between), (q, q, at_q), (q, hi, above)):
            if k < before + size:
                lo, hi, n = a, b, size
                break
            before += size
        if lo == hi:  # the middle slope is a tied value
            upper = lo if m % 2 or k + 1 < before + n else _next_above(xs, ys, lo)
            return (lo + upper) / 2
    left = np.empty(n)
    _collect(xs, ys, lo, hi, left)
    left.sort()
    middle = float(left[k - before])
    # Past the last one left comes hi, which is itself a slope of the series.
    upper = middle if m % 2 else float(left[k - before + 1]) if k - before + 1 < n else hi
    return (middle + upper) / 2
