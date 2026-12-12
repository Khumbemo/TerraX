"""Magnetic declination from the World Magnetic Model (WMM2025, NOAA NCEI and British Geological Survey; public domain).

The model is a degree-12 spherical-harmonic expansion of the main field with linear secular variation, valid 2025.0–2030.0.
Following the WMM2025 Technical Report: the geodetic position (WGS84) is converted to geocentric spherical coordinates, the
field is summed with Schmidt semi-normalised associated Legendre functions, then rotated back to the geodetic frame.
Declination D = atan2(Y, X), inclination I = atan2(Z, H). Coefficients: data/geomag/WMM2025.COF, as distributed by NOAA NCEI.
"""

from __future__ import annotations

import math
from datetime import date
from functools import lru_cache

from ..config import settings

A_REF = 6371.2  # km, geomagnetic reference radius
WGS84_A = 6378.137  # km
WGS84_F = 1 / 298.257223563
E2 = WGS84_F * (2 - WGS84_F)
MAX_N = 12


@lru_cache(maxsize=1)
def _model() -> tuple[float, str, list[list[float]], list[list[float]], list[list[float]], list[list[float]]]:
    """(epoch, name, g, h, ġ, ḣ) with g[n][m] in nT and nT/year."""
    lines = (settings().data_dir / "geomag" / "WMM2025.COF").read_text(encoding="ascii").splitlines()
    head = lines[0].split()
    epoch, name = float(head[0]), head[1]
    z = lambda: [[0.0] * (MAX_N + 1) for _ in range(MAX_N + 1)]
    g, h, gd, hd = z(), z(), z(), z()
    for ln in lines[1:]:
        p = ln.split()
        if not p or p[0].startswith("9999"):
            break
        n, m = int(p[0]), int(p[1])
        g[n][m], h[n][m], gd[n][m], hd[n][m] = (float(x) for x in p[2:6])
    return epoch, name, g, h, gd, hd


def decimal_year(d: date) -> float:
    start = date(d.year, 1, 1).toordinal()
    return d.year + (d.toordinal() - start) / (date(d.year + 1, 1, 1).toordinal() - start)


def model_name() -> str:
    return _model()[1]


def valid_years() -> tuple[float, float]:
    epoch = _model()[0]
    return epoch, epoch + 5


def field(lat: float, lon: float, alt_km: float, year: float) -> dict[str, float]:
    """Geomagnetic field components at a geodetic point: X (north), Y (east), Z (down), H, F in nT; D, I in degrees."""
    epoch, _, g0, h0, gd, hd = _model()
    dt = year - epoch
    phi, lam = math.radians(lat), math.radians(lon)
    # Geodetic → geocentric spherical (WGS84).
    sin_phi = math.sin(phi)
    rc = WGS84_A / math.sqrt(1 - E2 * sin_phi**2)
    p = (rc + alt_km) * math.cos(phi)
    zc = (rc * (1 - E2) + alt_km) * sin_phi
    r = math.hypot(p, zc)
    phi_c = math.asin(zc / r)
    theta = math.pi / 2 - phi_c  # geocentric colatitude
    ct, st = math.cos(theta), math.sin(theta)
    # Gauss-normalised Legendre functions P[n][m](cos θ) and their θ-derivatives, then Schmidt factors.
    pn = [[0.0] * (MAX_N + 1) for _ in range(MAX_N + 1)]
    dp = [[0.0] * (MAX_N + 1) for _ in range(MAX_N + 1)]
    pn[0][0] = 1.0
    for n in range(1, MAX_N + 1):
        for m in range(n + 1):
            if n == m:
                pn[n][m] = st * pn[n - 1][m - 1]
                dp[n][m] = st * dp[n - 1][m - 1] + ct * pn[n - 1][m - 1]
            else:
                k = ((n - 1) ** 2 - m**2) / ((2 * n - 1) * (2 * n - 3)) if n > 1 else 0.0
                pn[n][m] = ct * pn[n - 1][m] - (k * pn[n - 2][m] if n > 1 else 0.0)
                dp[n][m] = ct * dp[n - 1][m] - st * pn[n - 1][m] - (k * dp[n - 2][m] if n > 1 else 0.0)
    s = [[0.0] * (MAX_N + 1) for _ in range(MAX_N + 1)]
    s[0][0] = 1.0
    for n in range(1, MAX_N + 1):
        s[n][0] = s[n - 1][0] * (2 * n - 1) / n
        for m in range(1, n + 1):
            s[n][m] = s[n][m - 1] * math.sqrt((n - m + 1) * (2 if m == 1 else 1) / (n + m))
    br = bt = bp = 0.0
    for n in range(1, MAX_N + 1):
        ar = (A_REF / r) ** (n + 2)
        for m in range(n + 1):
            g = (g0[n][m] + dt * gd[n][m]) * s[n][m]
            h = (h0[n][m] + dt * hd[n][m]) * s[n][m]
            cm, sm = math.cos(m * lam), math.sin(m * lam)
            br += (n + 1) * ar * (g * cm + h * sm) * pn[n][m]
            bt -= ar * (g * cm + h * sm) * dp[n][m]
            bp -= ar * m * (-g * sm + h * cm) * pn[n][m] / st if st > 1e-10 else 0.0
    xs, ys, zs = -bt, bp, -br  # geocentric north, east, down
    psi = phi_c - phi
    x = xs * math.cos(psi) - zs * math.sin(psi)
    z = xs * math.sin(psi) + zs * math.cos(psi)
    y = ys
    hh = math.hypot(x, y)
    return {"X": x, "Y": y, "Z": z, "H": hh, "F": math.hypot(hh, z), "D": math.degrees(math.atan2(y, x)), "I": math.degrees(math.atan2(z, hh))}


def declination(lat: float, lon: float, on: date, alt_m: float = 0.0) -> dict:
    """Declination (degrees, east positive) at a place and date, or the reason it cannot be given."""
    lo, hi = valid_years()
    year = decimal_year(on)
    if not lo <= year < hi:
        return {"declination": None, "reason": f"{model_name()} covers {lo:g}–{hi:g}; for {on.isoformat()} enter the declination from a model for that date."}
    f = field(lat, lon, alt_m / 1000, year)
    return {"declination": f["D"], "model": model_name(), "date": on.isoformat(), "lat": lat, "lon": lon,
            "source": f"{model_name()} (NOAA NCEI and British Geological Survey), public domain"}
