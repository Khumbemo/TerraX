"""Spectral indices with their published definitions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .rio import Grid, Raster
from .stats import quantile_sorted

BAND_ROLES = [
    {"role": "blue", "label": "Blue", "s2": "B2", "l8": "B2"},
    {"role": "green", "label": "Green", "s2": "B3", "l8": "B3"},
    {"role": "red", "label": "Red", "s2": "B4", "l8": "B4"},
    {"role": "nir", "label": "NIR", "s2": "B8", "l8": "B5"},
    {"role": "swir1", "label": "SWIR 1", "s2": "B11", "l8": "B6"},
    {"role": "swir2", "label": "SWIR 2", "s2": "B12", "l8": "B7"},
]


def _nd(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        s = a + b
        return np.where(s == 0, np.nan, (a - b) / np.where(s == 0, 1, s))


def _ratio(num, den):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(den == 0, np.nan, num / np.where(den == 0, 1, den))


@dataclass(frozen=True)
class IndexDef:
    id: str
    name: str
    formula: str
    reference: str
    needs: tuple[str, ...]
    needs_reflectance: bool
    reading: str
    compute: Callable[[dict], np.ndarray]

    @property
    def short(self) -> str:
        return self.name.split(" —")[0]

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "formula": self.formula, "reference": self.reference, "needs": list(self.needs), "needsReflectance": self.needs_reflectance, "reading": self.reading}


INDICES = [
    IndexDef("ndvi", "NDVI — vegetation", "(NIR − Red) / (NIR + Red)", "Rouse et al. (1974)", ("nir", "red"), False,
             "Higher values mean denser, greener vegetation; water and bare surfaces are near or below 0.", lambda b: _nd(b["nir"], b["red"])),
    IndexDef("evi", "EVI — vegetation (less saturation)", "2.5 (NIR − Red) / (NIR + 6 Red − 7.5 Blue + 1)", "Huete et al. (2002)", ("nir", "red", "blue"), True,
             "Like NDVI but less saturated over dense canopy; typical vegetated range 0.2–0.8.",
             lambda b: _ratio(2.5 * (b["nir"] - b["red"]), b["nir"] + 6 * b["red"] - 7.5 * b["blue"] + 1)),
    IndexDef("savi", "SAVI — vegetation on bright soil", "1.5 (NIR − Red) / (NIR + Red + 0.5)", "Huete (1988), L = 0.5", ("nir", "red"), True,
             "Reduces soil-brightness effects where vegetation cover is sparse.", lambda b: _ratio(1.5 * (b["nir"] - b["red"]), b["nir"] + b["red"] + 0.5)),
    IndexDef("ndwi", "NDWI — open water", "(Green − NIR) / (Green + NIR)", "McFeeters (1996)", ("green", "nir"), False,
             "Positive values usually indicate open water.", lambda b: _nd(b["green"], b["nir"])),
    IndexDef("ndmi", "NDMI — vegetation moisture", "(NIR − SWIR1) / (NIR + SWIR1)", "Gao (1996)", ("nir", "swir1"), False,
             "Higher values mean more water in the canopy; low values indicate water stress.", lambda b: _nd(b["nir"], b["swir1"])),
    IndexDef("nbr", "NBR — burn severity", "(NIR − SWIR2) / (NIR + SWIR2)", "Key & Benson (2006)", ("nir", "swir2"), False,
             "Healthy vegetation is high; recently burned areas are low. Compare dates (dNBR) to map burn severity.", lambda b: _nd(b["nir"], b["swir2"])),
    IndexDef("ndbi", "NDBI — built-up areas", "(SWIR1 − NIR) / (SWIR1 + NIR)", "Zha et al. (2003)", ("swir1", "nir"), False,
             "Positive values often indicate built-up or bare surfaces.", lambda b: _nd(b["swir1"], b["nir"])),
]
BY_ID = {d.id: d for d in INDICES}


def index_def(i: str) -> IndexDef:
    if i not in BY_ID:
        raise ValueError(f"Unknown spectral index “{i}”.")
    return BY_ID[i]


def missing_bands(i: str, bands: dict) -> list[str]:
    return [r for r in index_def(i).needs if bands.get(r) is None]


def guess_band_map(n: int) -> dict:
    """Band roles guessed from the band count for common export orders (always confirmed by the user)."""
    if n == 2:
        return {"red": 0, "nir": 1}
    if n in (4, 5):
        return {"blue": 0, "green": 1, "red": 2, "nir": 3}
    if n >= 6:
        return {"blue": 0, "green": 1, "red": 2, "nir": 3, "swir1": 4, "swir2": 5}
    if n == 3:
        return {"red": 0, "green": 1, "blue": 2}
    return {}


def _sorted_sample(g: Grid | np.ndarray) -> np.ndarray:
    flat = (g.data if isinstance(g, Grid) else g).ravel()
    s = flat[:: max(1, flat.size // 20000)]
    return np.sort(s[np.isfinite(s)])


def looks_scaled(g: Grid | np.ndarray) -> bool:
    """Median of valid values above 1.5: reflectance scaled by 10,000."""
    s = _sorted_sample(g)
    return s.size > 0 and quantile_sorted(s, 0.5) > 1.5


# USGS Landsat Collection 2 Level-2 surface reflectance: reflectance = DN × 0.0000275 − 0.2, so reflectance 0 is DN 7273.
LANDSAT_C2_L2 = (0.0000275, -0.2)
LANDSAT_NOTE = ("Band values look like Landsat Collection 2 Level-2 digital numbers (every band's darkest 1 % is above 5,000, while reflectance "
                "×10,000 starts near 0), so they were converted to reflectance with the USGS scale and offset: DN × 0.0000275 − 0.2.")


def looks_landsat_c2(samples: list[np.ndarray]) -> bool:
    """Every band's 1st percentile (of values above 0, the fill value) at or above 5,000 and none above 65,535."""
    seen = False
    for a in samples:
        s = _sorted_sample(a)
        s = s[s > 0]
        if s.size == 0:
            continue
        if quantile_sorted(s, 0.01) < 5000 or s[-1] > 65535:
            return False
        seen = True
    return seen


@dataclass
class IndexPlan:
    """A spectral index ready to compute on any rows of a raster."""

    d: IndexDef
    idx: list[int]
    scale: float
    notes: list[str]
    offset: float = 0.0

    def compute(self, arrays: list[np.ndarray]) -> np.ndarray:
        b = {r: a.astype(np.float64) * self.scale + self.offset for r, a in zip(self.d.needs, arrays, strict=True)}
        with np.errstate(all="ignore"):
            out = self.d.compute(b)
        return np.where(np.isfinite(out), out, np.nan).astype(np.float32)

    def rows(self, raster: Raster, r0: int, r1: int) -> np.ndarray:
        return self.compute(raster.read_rows(self.idx, r0, r1))


def plan_index(raster: Raster, index: str, bands: dict, sample: list[np.ndarray] | None = None) -> IndexPlan:
    """Checks the band roles and decides the reflectance scale (from `sample`, or a decimated read of the raster)."""
    d = index_def(index)
    miss = missing_bands(index, bands)
    if miss:
        raise ValueError(f"{d.short} needs these bands assigned: {', '.join(miss)}.")
    idx = [int(bands[r]) for r in d.needs]
    if len(set(idx)) != len(idx):
        raise ValueError("Assign a different band to each role.")
    notes: list[str] = []
    scale, offset = 1.0, 0.0
    if sample is None:
        sample = raster.overview(idx)
    if looks_landsat_c2(sample):
        scale, offset = LANDSAT_C2_L2
        notes.append(LANDSAT_NOTE)
    elif d.needs_reflectance:
        if any(looks_scaled(a) for a in sample):
            scale = 1 / 10000
            notes.append(f"{d.short} uses absolute reflectance; band values look scaled by 10,000 (as in Sentinel-2 L2A from Earth Engine) and were divided by 10,000. Raw ESA L2A files from 2022 onward also need the −1000 offset removed first.")
    band_text = ", ".join(f"band {i + 1} = {r.upper()}" for r, i in zip(d.needs, idx, strict=True))
    notes.insert(0, f"{d.short} = {d.formula} ({d.reference}); {band_text}. {d.reading}")
    return IndexPlan(d, idx, scale, notes, offset)


def compute_index_grid(raster: Raster, index: str, bands: dict) -> tuple[Grid, list[str]]:
    """The index on the whole analysis grid (scale decided from the whole grid)."""
    d = index_def(index)
    if missing_bands(index, bands):
        plan_index(raster, index, bands, sample=[])  # raises the missing-bands message
    grids = raster.read_bands([int(bands[r]) for r in d.needs])
    plan = plan_index(raster, index, bands, sample=[g.data for g in grids])
    g0 = grids[0]
    return Grid(g0.width, g0.height, plan.compute([g.data for g in grids]), g0.resample_factor), plan.notes
