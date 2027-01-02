"""Per-pixel disturbances in a dense image series: a seasonal model, monitored forward, with several breaks and recovery.

In the manner of CCDC (Zhu & Woodcock 2014), each pixel's clear observations (tᵢ in decimal years, yᵢ an index such as
NDVI) are followed through time with a season-trend model

    ŷ(t) = a + b·t + c·cos 2πt + d·sin 2πt                         (trend and an annual cycle)

so images from any month can be compared: the expected value already includes the season.

1. Fit the model on the first `INIT` clear observations of a segment (extended until they span at least a year, so the
   annual cycle is defined), and take σ, the usual size of its errors: 1.4826 × the median of |y − ŷ| × √(n / (n − 4)). As
   in CCDC, the window must be stable: its trend
   over the window (b × span) and its first and last residuals all smaller than the threshold below; if not, it moves
   one observation later. So a disturbance in a pixel's first year of clear data cannot be detected: it has no stable
   year before it.
   CCDC takes the root-mean-square error for σ. A few dates with snow, shadow or haze that the cloud mask lets through
   raise that so much that real losses stay below 3σ; the median hardly moves. Since it gives a smaller σ, a drop is
   confirmed by 5 observations instead of 3, or the bad dates themselves would be mapped more often. On Sentinel-2
   places labelled by people that were kept for testing, both together missed fewer losses (NDVI 60 → 45 %, NBR 32 →
   27 %) with fewer false alarms in untouched forest (9.3 → 5.0 %, 4.6 → 2.5 %).
2. Step through the following observations. One whose residual y − ŷ is a drop of at least max(k·σ, min_drop) is
   anomalous. `consecutive` anomalous observations in a row confirm a disturbance, dated by the first of them; an
   anomalous observation followed by a normal one is treated as noise (cloud edge, haze) and left out of the fit.
   Normal observations are added to the segment and the model refitted.
3. After a disturbance a new segment starts at its first anomalous observation, and steps 1–2 repeat, so a pixel can
   have several disturbances. Recovery compares levels (the series without its season): the old segment's trend at
   the drop, L₀, with the level at the end, L₁ (`_end_level`). The share regained is 1 − (L₀ − L₁) / |drop|. (The
   new segment's slope alone would leave out the first, fastest regrowth, before the segment is stable.)

Only drops are mapped (forest loss, fire, clearing); a rise is not a disturbance here. TerraX's choices, stated in the
report: one harmonic (CCDC adds more with more data), a one-sided threshold on one index (CCDC tests several bands
together), and no outlier screening besides the consecutive-observation rule.

References: Zhu Z, Woodcock CE (2014) Continuous change detection and classification of land cover using all available
Landsat data. Remote Sensing of Environment 144: 152–171. Verbesselt J, Zeileis A, Herold M (2012) Near real-time
disturbance detection using satellite image time series. Remote Sensing of Environment 123: 98–108.
"""

from __future__ import annotations

import numpy as np
from numba import njit

from .rasterset import CONFIRM

INIT = 8  # observations to start a segment: four coefficients and four degrees of freedom
MAX_BREAKS = 8  # recorded per pixel


@njit(cache=True)
def _add(xtx: np.ndarray, xty: np.ndarray, x: np.ndarray, y: np.ndarray, i: int) -> None:
    """Adds observation i to the normal equations of the least-squares fit."""
    for r in range(4):
        xty[r] += x[i, r] * y[i]
        for c in range(4):
            xtx[r, c] += x[i, r] * x[i, c]


@njit(cache=True)
def _fit(xtx: np.ndarray, xty: np.ndarray) -> np.ndarray:
    """Least-squares season-trend coefficients from the normal equations of the used observations."""
    a = xtx.copy()
    for r in range(4):
        a[r, r] += 1e-9  # keeps a degenerate window solvable; far below any real signal
    return np.linalg.solve(a, xty)


@njit(cache=True)
def _sigma(beta: np.ndarray, x: np.ndarray, y: np.ndarray, use: np.ndarray, start: int, stop: int) -> float:
    """The usual size of the model's errors at the used observations in [start, stop): 1.4826 × their median absolute value (the standard deviation
    for normal errors), × √(n / (n − 4)) for the four fitted coefficients."""
    e = np.empty(stop - start)
    n = 0
    for i in range(start, stop):
        if use[i]:
            e[n] = abs(y[i] - _predict(beta, x, i))
            n += 1
    return 1.4826 * np.median(e[:n]) * np.sqrt(n / max(n - 4, 1))


@njit(cache=True)
def _predict(beta: np.ndarray, x: np.ndarray, i: int) -> float:
    return beta[0] + beta[1] * x[i, 1] + beta[2] * x[i, 2] + beta[3] * x[i, 3]


@njit(cache=True)
def _end_level(beta: np.ndarray, x: np.ndarray, t: np.ndarray, y: np.ndarray, use: np.ndarray, start: int, stop: int) -> float:
    """The series' level without its season at the end of the segment [start, stop): the mean of its last half-year (at least three observations),
    carried on to the last date along the trend of its last two years. The segment's own straight trend overshoots regrowth that levels off, and the
    mean alone lags behind steady regrowth. In made-up series of known regrowth, steady or levelling off, the median error is under 2 % of the drop."""
    end = t[stop - 1]
    near_t = near_v = 0.0
    near = n = 0
    st = sv = stt = stv = 0.0
    for i in range(stop - 1, start - 1, -1):
        back = t[i] - end
        if near >= 3 and back < -2.0:
            break
        if not use[i]:
            continue
        v = y[i] - _predict(beta, x, i) + beta[0] + beta[1] * t[i]
        if near < 3 or back >= -0.5:
            near_t += back
            near_v += v
            near += 1
        st += back
        sv += v
        stt += back * back
        stv += back * v
        n += 1
    spread = n * stt - st * st
    slope = (n * stv - st * sv) / spread if spread > 1e-9 else 0.0
    return near_v / near - slope * near_t / near


@njit(cache=True)
def _init_end(t: np.ndarray, start: int, m: int) -> int:
    """End (exclusive) of a segment's starting window: INIT observations spanning at least a year, or −1."""
    j = start + INIT
    while j <= m and t[j - 1] - t[start] < 1.0:
        j += 1
    return j if j <= m else -1


@njit(cache=True, nogil=True)
def monitor(t: np.ndarray, y: np.ndarray, k: float, consecutive: int, min_drop: float, out_idx: np.ndarray, out_mag: np.ndarray,
            out_n: np.ndarray, out_recovery: np.ndarray, out_valid: np.ndarray, out_needed: np.ndarray) -> None:
    """For values y (dates × pixels, NaN = cloud) at times t (dates, decimal years): per pixel the date indices of up
    to MAX_BREAKS disturbances (out_idx, −1 after the last), their drops (out_mag, negative), their count (out_n), the
    recovery after the last one (out_recovery, NaN when its segment is too short to measure), whether the pixel had
    enough clear observations to start a model (out_valid) and the drop its last model asked for, max(k·σ, min_drop)
    (out_needed, NaN without a model)."""
    n_dates, n_pix = y.shape
    terms = np.ones((n_dates, 4))  # 1, t, cos 2πt and sin 2πt of every date
    for d in range(n_dates):
        a = 2.0 * np.pi * t[d]
        terms[d, 1], terms[d, 2], terms[d, 3] = t[d], np.cos(a), np.sin(a)
    xtx = np.empty((4, 4))
    xty = np.empty(4)
    xv = np.empty((n_dates, 4))  # the terms, times, values and date numbers of one pixel's clear observations
    tv = np.empty(n_dates)
    yv = np.empty(n_dates)
    di = np.empty(n_dates, dtype=np.int64)
    use = np.empty(n_dates, dtype=np.bool_)
    for p in range(n_pix):
        m = 0
        for d in range(n_dates):
            if np.isfinite(y[d, p]):
                tv[m], yv[m], di[m] = t[d], y[d, p], d
                for c in range(4):
                    xv[m, c] = terms[d, c]
                m += 1
        nb = 0
        before = np.nan  # the level at the last drop
        out_recovery[p] = np.nan
        out_valid[p] = False
        out_needed[p] = np.nan
        start = 0
        while True:
            j = _init_end(tv, start, m)
            if j < 0:
                break
            xtx[:], xty[:] = 0.0, 0.0
            for i in range(start, m):
                use[i] = i < j
                if use[i]:
                    _add(xtx, xty, xv, yv, i)
            beta = _fit(xtx, xty)
            limit = max(k * _sigma(beta, xv, yv, use, start, j), min_drop)
            if (abs(beta[1]) * (tv[j - 1] - tv[start]) >= limit or abs(yv[start] - _predict(beta, xv, start)) >= limit
                    or abs(yv[j - 1] - _predict(beta, xv, j - 1)) >= limit):
                start += 1  # not stable yet: try the window one observation later
                continue
            out_valid[p] = True
            upto = j  # the model is fitted on the used observations before this one
            fresh = True  # `limit` belongs to the model as it is now
            run = 0
            first = -1
            drop = 0.0
            broke = False
            for i in range(j, m):
                r = yv[i] - _predict(beta, xv, i)
                if r <= -min_drop and not fresh:  # σ is only needed here: no smaller drop can count
                    limit = max(k * _sigma(beta, xv, yv, use, start, upto), min_drop)
                    fresh = True
                if r <= -min_drop and r <= -limit:
                    if run == 0:
                        first, drop = i, 0.0
                    run += 1
                    drop += r
                    if run == consecutive:
                        if nb < MAX_BREAKS:
                            out_idx[p, nb] = di[first]
                            out_mag[p, nb] = drop / consecutive
                        nb += 1
                        before = beta[0] + beta[1] * tv[first]  # as the model puts it, which the drop is measured from too
                        start = first
                        broke = True
                        out_recovery[p] = np.nan  # measured on the next segment, if it can be fitted
                        break
                else:
                    run = 0
                    use[i] = True  # pending anomalies stay out of the fit
                    _add(xtx, xty, xv, yv, i)
                    beta = _fit(xtx, xty)
                    upto = i + 1
                    fresh = False
            out_needed[p] = limit if fresh else max(k * _sigma(beta, xv, yv, use, start, upto), min_drop)
            if not broke:
                if nb > 0 and nb <= MAX_BREAKS:  # the segment after the last break ran to the end: its level there is what was regained
                    out_recovery[p] = 1.0 - (before - _end_level(beta, xv, tv, yv, use, start, m)) / -out_mag[p, nb - 1]
                break
        out_n[p] = nb
        for b in range(min(nb, MAX_BREAKS), MAX_BREAKS):
            out_idx[p, b] = -1
            out_mag[p, b] = np.nan


def fit_seasonal(t: np.ndarray, y: np.ndarray, min_drop: float, k: float = 3.0, consecutive: int = CONFIRM) -> dict[str, np.ndarray]:
    """Arrays per pixel from `monitor`, for y of shape (dates, pixels)."""
    n_pix = y.shape[1]
    out = {"index": np.full((n_pix, MAX_BREAKS), -1, dtype=np.int64), "magnitude": np.full((n_pix, MAX_BREAKS), np.nan),
           "count": np.zeros(n_pix, dtype=np.int64), "recovery": np.full(n_pix, np.nan), "valid": np.zeros(n_pix, dtype=np.bool_), "needed": np.full(n_pix, np.nan)}
    # Whole years subtracted: the trend term stays well conditioned and the annual cycle (in t mod 1) is unchanged.
    t = np.asarray(t, dtype=np.float64)
    t = t - np.floor(t.min())
    monitor(np.ascontiguousarray(t), np.ascontiguousarray(y, dtype=np.float64), float(k), int(consecutive), float(min_drop),
            out["index"], out["magnitude"], out["count"], out["recovery"], out["valid"], out["needed"])
    return out
