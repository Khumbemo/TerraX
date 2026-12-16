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


#: Sentinel-2 L2A digital numbers are reflectance × 10,000; from processing baseline 04.00 (25 January 2022) ESA adds
#: BOA_ADD_OFFSET = −1000, i.e. reflectance = (DN − 1000) / 10,000.
S2_SCALE, S2_OFFSET_DN = 10_000.0, 1000.0
#: The darkest natural surfaces (clear water in the NIR and SWIR, deep shadow) reflect under about 0.02, so with the
#: offset a scene's darkest values sit between 1000 and about 1200.
S2_DARK_DN = 200.0


def reflectance_scale(samples: list[np.ndarray]) -> tuple[float, float, str | None, str]:
    """(scale, offset) turning these bands into surface reflectance (reflectance = DN × scale + offset), a note, and the
    kind: "landsat" (Collection 2 Level-2), "s2-offset" or "s2" (Sentinel-2-like reflectance × 10,000, with or without
    the 2022 offset), "s2-unknown" (× 10,000, offset undecidable), or "reflectance" (already 0–1, unchanged).

    The offset is judged from the data, since a GeoTIFF exported from an L2A product keeps no metadata: a value below
    1000 would be negative reflectance with the offset, so it proves there is none; darkest values just above 1000 (below
    1000 + S2_DARK_DN) are what dark surfaces give with it. A scene without dark surfaces (a desert) cannot tell."""
    if looks_landsat_c2(samples):
        return LANDSAT_C2_L2[0], LANDSAT_C2_L2[1], LANDSAT_NOTE, "landsat"
    tops, floors = [], []
    for a in samples:
        s = _sorted_sample(a)
        s = s[s > 0]  # 0 is the fill value of L2A products
        if s.size:
            tops.append(quantile_sorted(s, 0.99))
            floors.append(quantile_sorted(s, 0.001))
    if not tops or max(tops) <= 2:
        return 1.0, 0.0, None, "reflectance"
    floor = min(floors)
    if floor < S2_OFFSET_DN:
        return 1 / S2_SCALE, 0.0, ("Band values look like reflectance × 10,000 (as in Sentinel-2 L2A) and were divided by 10,000; values below 1000 occur, "
                                   "so they carry no processing-baseline offset."), "s2"
    if floor < S2_OFFSET_DN + S2_DARK_DN:
        return 1 / S2_SCALE, -S2_OFFSET_DN / S2_SCALE, (
            f"Band values look like Sentinel-2 L2A digital numbers with the processing-baseline offset (products since January 2022): the darkest "
            f"surfaces sit at {floor:,.0f}, just above 1000, where water and shadow fall once 1000 is added, so reflectance = (DN − 1000) / 10,000. "
            "Without removing it, normalised-difference indices shrink towards 0."), "s2-offset"
    return 1 / S2_SCALE, 0.0, (
        f"Band values look like reflectance × 10,000 and were divided by 10,000. Whether they carry the 2022 processing-baseline offset (−1000) cannot "
        f"be told from this scene (its darkest values are {floor:,.0f}: no water or deep shadow); if the file comes from a Sentinel-2 L2A product "
        "processed since January 2022, subtract 1000 before uploading, or index values will be shrunk towards 0."), "s2-unknown"


@dataclass
class IndexPlan:
    """A spectral index ready to compute on any rows of a raster."""

    d: IndexDef
    idx: list[int]
    scale: float
    notes: list[str]
    offset: float = 0.0
    kind: str = "reflectance"  # how the band values were turned into reflectance (reflectance_scale)

    def compute(self, arrays: list[np.ndarray]) -> np.ndarray:
        return self.compute_counted(arrays)[0]

    def compute_counted(self, arrays: list[np.ndarray]) -> tuple[np.ndarray, int]:
        """The index, and how many cells were fill: every band it uses exactly 0, as Sentinel-2 L2A and Landsat
        products write outside the swath. Without a declared no-data value such cells would read as real values
        (EVI and SAVI give 0 there), so they are no data."""
        fill = np.all(np.stack([a == 0 for a in arrays]), axis=0)
        b = {r: a.astype(np.float64) * self.scale + self.offset for r, a in zip(self.d.needs, arrays, strict=True)}
        with np.errstate(all="ignore"):
            out = self.d.compute(b)
        out = np.where(np.isfinite(out) & ~fill, out, np.nan).astype(np.float32)
        return out, int(fill.sum())

    def rows(self, raster: Raster, r0: int, r1: int) -> np.ndarray:
        return self.compute(raster.read_rows(self.idx, r0, r1))

    def rows_counted(self, raster: Raster, r0: int, r1: int) -> tuple[np.ndarray, int]:
        return self.compute_counted(raster.read_rows(self.idx, r0, r1))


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
    if sample is None:
        sample = raster.overview(idx)
    # The same decision as the Water tool: Landsat Collection 2, Sentinel-2 with or without the 2022 offset, or
    # reflectance already. Normalised differences are unchanged by a scale but not by an offset, so every index needs it.
    scale, offset, note, kind = reflectance_scale(sample)
    if note and (kind != "s2" or d.needs_reflectance):
        notes.append(note)
    band_text = ", ".join(f"band {i + 1} = {r.upper()}" for r, i in zip(d.needs, idx, strict=True))
    notes.insert(0, f"{d.short} = {d.formula} ({d.reference}); {band_text}. {d.reading}")
    return IndexPlan(d, idx, scale, notes, offset, kind)


def compute_index_grid(raster: Raster, index: str, bands: dict) -> tuple[Grid, list[str]]:
    """The index on the whole analysis grid (scale decided from the whole grid)."""
    d = index_def(index)
    if missing_bands(index, bands):
        plan_index(raster, index, bands, sample=[])  # raises the missing-bands message
    grids = raster.read_bands([int(bands[r]) for r in d.needs])
    plan = plan_index(raster, index, bands, sample=[g.data for g in grids])
    g0 = grids[0]
    return Grid(g0.width, g0.height, plan.compute([g.data for g in grids]), g0.resample_factor), plan.notes
