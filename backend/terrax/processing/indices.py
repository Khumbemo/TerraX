"""Spectral indices with their published definitions."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TypeVar

import numpy as np

from .rio import Grid, Raster, fill_cells
from .stats import quantile_sorted

BAND_ROLES = [
    {"role": "blue", "label": "Blue", "s2": "B2", "l8": "B2"},
    {"role": "green", "label": "Green", "s2": "B3", "l8": "B3"},
    {"role": "red", "label": "Red", "s2": "B4", "l8": "B4"},
    {"role": "nir", "label": "NIR", "s2": "B8", "l8": "B5"},
    {"role": "swir1", "label": "SWIR 1", "s2": "B11", "l8": "B6"},
    {"role": "swir2", "label": "SWIR 2", "s2": "B12", "l8": "B7"},
]


#: Reflectance under this is 0: one step is 0.0001 in Sentinel-2 numbers and 0.0000275 in Landsat's, and a number that stores exactly 0 leaves a rounding rest.
ND_ZERO = 1e-6


def _nd(a, b):
    """(a − b) / (a + b) of two reflectances, between −1 and 1. Reflectance cannot be negative: over dark water the atmospheric correction
    leaves noise around 0, and there a sum near 0 would blow the ratio up (to a mean NDVI of 480 million in one real scene). So negative values
    count as 0, and where both are 0 there is no value."""
    with np.errstate(divide="ignore", invalid="ignore"):
        a, b = (np.where(x < ND_ZERO, 0.0, x) for x in (a, b))  # NaN stays NaN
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


#: Values of a band that decide its scale.
SCALE_SAMPLE = 200_000


def _sorted_sample(g: Grid | np.ndarray) -> np.ndarray:
    """Up to SCALE_SAMPLE finite values in ascending order, from places spread over the whole image at random (the same ones
    on every run). Every n-th value would be a few whole columns whenever n shares a factor with the image's width."""
    flat = (g.data if isinstance(g, Grid) else g).ravel()
    s = flat if flat.size <= SCALE_SAMPLE else flat[np.random.default_rng(0).integers(0, flat.size, SCALE_SAMPLE)]
    return np.sort(s[np.isfinite(s)])


# USGS Landsat Collection 2 Level-2 surface reflectance: reflectance = DN × 0.0000275 − 0.2, so reflectance 0 is DN 7273.
LANDSAT_C2_L2 = (0.0000275, -0.2)
LANDSAT_NOTE = ("Band values look like Landsat Collection 2 Level-2 digital numbers (every band's darkest 1 % is above 5,000, while reflectance "
                "×10,000 starts near 0), so they were converted to reflectance with the USGS scale and offset: DN × 0.0000275 − 0.2.")


#: Cloud, snow and bright sand fill every band of a Sentinel-2 image with numbers over 5,000 too. What tells them apart is the top: a reflectance
#: of 0.24 is 16,000 in Landsat's numbers, and there is vegetation, soil or cloud that bright in most images; in Sentinel-2's it would be 1.5 or 1.6.
#: Measured on 130 real scenes, each in all three formats, by the 99th percentile of the brightest band: of 11,395 cut-outs of 100 × 100 cells at
#: most one with Sentinel-2 numbers lay above 16,000 and would be read as Landsat (before: 2 to 12 %); of those in Landsat numbers 7 to 8 % lie below
#: (5 % of 400 × 400 cells, 3 % of whole scenes): water, burnt or other dark ground, where nothing in the numbers tells, so the person is asked.
LANDSAT_TOP_DN = 16_000.0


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
#: Ground that reflects 0.10 to 0.12 stores the same numbers without the offset, so a few dark values prove nothing. Water and
#: deep shadow are dark in every band: at least this share of the cells must be, in an image of at least so many cells. Measured on
#: 130 real scenes, each in both formats, in cut-outs without vegetation: the darkest values alone were wrong in 46 % of those of
#: 24 × 24 cells, 31 % of 100 × 100 and 21 % of 400 × 400; with this share in 6, 1.4 and 0 % (20, 8 and 0 % on the last 40 scenes).
S2_DARK_SHARE, S2_DARK_MIN_CELLS = 0.01, 160_000
#: ESA added the offset so that negative reflectance is not cut off, so scenes that carry it do hold values under 1000:
#: up to 7 % of a band in low winter sun. Few lie under 800 (reflectance −0.02), while without the offset dark ground and
#: water do. TerraX's own limits, set on 90 random L2A scenes whose metadata give the offset. Not proof: in steep mountains
#: in winter, 1 % of green lay under 800 with the offset, so the red of vegetation, where there is any, goes first.
S2_NO_OFFSET_DN = 800.0
S2_NO_OFFSET_SHARE = 0.0002
#: Dense vegetation: near-infrared at least this far above red (reflectance 0.2; the difference is free of the offset).
#: Leaves absorb red light, so there red itself starts at a reflectance of 0.01 to 0.07: below 1000 as stored without the
#: offset, above it with. Set on 90 random scenes, each in both formats.
S2_PLANT_DN = 2000.0
S2_PLANT_RED_MAX_DN = 2500.0  # above this the "vegetation" is haze or cloud
S2_PLANT_MIN_CELLS, S2_PLANT_MIN_SHARE = 50, 0.01


def _red_of_plants(red: np.ndarray, nir: np.ndarray) -> tuple[bool | None, float]:
    """Whether band values × 10,000 carry the 2022 offset, judged from the red of dense vegetation, and that red (its darkest
    1 %). None when there is too little vegetation to tell: a few green cells in a desert may hold dust or mixed ground."""
    with np.errstate(invalid="ignore"):
        seen = (red > 0) & (nir > 0)
        plants = seen & (nir - red >= S2_PLANT_DN)
    n = int(plants.sum())
    if n < S2_PLANT_MIN_CELLS:
        return None, math.nan
    low = float(np.percentile(red[plants], 1))
    if low < S2_OFFSET_DN:
        return False, low
    return (True if low < S2_PLANT_RED_MAX_DN and n >= S2_PLANT_MIN_SHARE * seen.sum() else None), low


def red_and_nir(raster: Raster, bands: dict) -> tuple[np.ndarray, np.ndarray] | None:
    """A decimated read of the red and near-infrared bands for reflectance_scale, when both are named."""
    if bands.get("red") is None or bands.get("nir") is None or int(bands["red"]) == int(bands["nir"]):
        return None
    red, nir = raster.overview([int(bands["red"]), int(bands["nir"])])
    return red, nir


#: What a person can say about an uploaded image's numbers (the "s2Offset" setting): let TerraX work it out, they are Sentinel-2 numbers and 1000
#: was added to them, they are and it was not, or they are Landsat Collection 2 numbers.
S2_SAID = ("auto", "added", "none", "landsat")


class OffsetUnknown(ValueError):
    """Nothing in these images tells how their numbers are stored, and the result depends on it: the person is asked. `images` may or may not have
    1000 added to their Sentinel-2 numbers; those also in `bright` may hold Landsat numbers instead."""

    def __init__(self, images: list[Raster], bright: Iterable[Raster] = ()):
        self.images, self.bright = images, list(bright)
        plain = [r for r in images if r not in self.bright]
        said = []
        if plain:
            said.append(f"TerraX cannot tell whether 1000 was added to the Sentinel-2 numbers of {_names(plain)}: {'it shows' if len(plain) == 1 else 'they show'} too little "
                        "dense vegetation, water or deep shadow to judge by.")
        if self.bright:
            said.append(f"TerraX cannot tell whether {_names(self.bright)} {'holds' if len(self.bright) == 1 else 'hold'} Sentinel-2 numbers of something very bright (cloud, snow, "
                        "sand) or Landsat Collection 2 numbers of something dark (water, burnt ground): both look the same.")
        super().__init__(" ".join(said) + f" Index values depend on it, so choose it for {'this image' if len(images) == 1 else 'each of these images'} under “Sentinel-2 numbers” "
                         "and run again.")

    @property
    def ask(self) -> dict:
        """For the web app: the setting to show, and the images it is asked for."""
        return {"setting": "s2Offset", "images": [r.key for r in self.images]}


def _names(images: Iterable[Raster]) -> str:
    return ", ".join(r.meta.filename for r in images)


T = TypeVar("T")
U = TypeVar("U")


def all_told(items: Iterable[T], read: Callable[[T], U]) -> list[U]:
    """`read` of every item; the images whose offset cannot be told are asked about together, not one run at a time."""
    out, unknown, bright = [], [], []
    for x in items:
        try:
            out.append(read(x))
        except OffsetUnknown as e:
            unknown += e.images
            bright += e.bright
    if unknown:
        raise OffsetUnknown(unknown, bright)
    return out


def raster_scale(raster: Raster, samples: list[np.ndarray], bands: dict) -> tuple[float, float, str | None, str]:
    """reflectance_scale for an image, with what the person said about it. Raises OffsetUnknown when neither tells."""
    try:
        found = reflectance_scale(samples, red_and_nir(raster, bands), raster.s2_offset)
        if found[3] == "s2-or-landsat":  # the other bands may tell: cloud and snow are dark in the shortwave infrared, land is bright in the near-infrared
            named = sorted({int(bands[b["role"]]) for b in BAND_ROLES if bands.get(b["role"]) is not None})
            if len(named) > len(samples):
                found = reflectance_scale(raster.overview(named), red_and_nir(raster, bands), raster.s2_offset)
    except ValueError as e:
        raise ValueError(f"{raster.meta.filename}: {e}") from None
    if found[3] in ("s2-unknown", "s2-or-landsat"):
        raise OffsetUnknown([raster], [raster] if found[3] == "s2-or-landsat" else [])
    return found


def reflectance_scale(samples: list[np.ndarray], plants: tuple[np.ndarray, np.ndarray] | None = None, said: str = "auto") -> tuple[float, float, str | None, str]:
    """What the numbers themselves show (_judge_scale), or what the person `said` about the image (S2_SAID). The person is followed
    even where the numbers speak against it, and the note then says so; only what cannot be is refused."""
    scale, offset, note, kind = _judge_scale(samples, plants)
    if said == "auto":
        return scale, offset, note, kind
    if said == "landsat":
        if kind == "reflectance":
            raise ValueError("the values look like reflectance from 0 to about 1, not Landsat Collection 2 numbers. Leave “Sentinel-2 numbers” at “Work it out” for "
                             "this image (s2Offset: auto).")
        doubt = f" The image suggests the opposite; check the setting. What TerraX found: {note}" if kind in ("s2", "s2-offset", "s2-unknown") else ""
        return LANDSAT_C2_L2[0], LANDSAT_C2_L2[1], f"Landsat Collection 2 Level-2 numbers, set by hand: reflectance = DN × 0.0000275 − 0.2 (USGS).{doubt}", "landsat"
    if kind in ("reflectance", "landsat"):
        what = "reflectance from 0 to about 1" if kind == "reflectance" else "Landsat Collection 2 numbers"
        raise ValueError(f"the values look like {what}, not Sentinel-2 numbers, so nothing can be said about 1000 added to them. Leave “Sentinel-2 numbers” at "
                         "“Work it out” for this image (s2Offset: auto).")
    added = said == "added"
    how = "1000 was added to this image's numbers, so reflectance = (DN − 1000) / 10,000" if added else "1000 was not added to this image's numbers, so reflectance = DN / 10,000"
    doubt = f" The image suggests the opposite; check the setting. What TerraX found: {note}" if kind in ("s2", "s2-offset") and (kind == "s2-offset") != added else ""
    return 1 / S2_SCALE, -S2_OFFSET_DN / S2_SCALE if added else 0.0, f"Sentinel-2 numbers set by hand: {how}.{doubt}", "s2-offset" if added else "s2"


def _judge_scale(samples: list[np.ndarray], plants: tuple[np.ndarray, np.ndarray] | None = None) -> tuple[float, float, str | None, str]:
    """(scale, offset) turning these bands into surface reflectance (reflectance = DN × scale + offset), a note, and the
    kind: "landsat" (Collection 2 Level-2), "s2-offset" or "s2" (Sentinel-2-like reflectance × 10,000, with or without
    the 2022 offset), "s2-unknown" (× 10,000, offset undecidable), "s2-or-landsat" (bright in the one, dark in the other:
    LANDSAT_TOP_DN), or "reflectance" (already 0–1, unchanged).

    The offset is judged from the data, since a GeoTIFF exported from an L2A product keeps no metadata: first from the
    red of dense vegetation, when `plants` gives the image's red and near-infrared bands; then from its darkest values:
    more than a trace below S2_NO_OFFSET_DN means there is no offset, otherwise places below 1000 + S2_DARK_DN in every band
    are what water and shadow give with it. A scene with neither vegetation nor such places (a desert, full cloud), or a
    small one, cannot tell."""
    if looks_landsat_c2(samples):
        top = max(quantile_sorted(s, 0.99) for s in map(_sorted_sample, samples) if s.size)
        if top < LANDSAT_TOP_DN:
            return 1 / S2_SCALE, 0.0, f"Band values from 5,000 to {top:,.0f} fit both bright ground in Sentinel-2 numbers and dark ground in Landsat numbers.", "s2-or-landsat"
        return LANDSAT_C2_L2[0], LANDSAT_C2_L2[1], LANDSAT_NOTE, "landsat"
    tops, floors, dark = [], [], 0.0
    for a in samples:
        s = _sorted_sample(a)
        s = s[s > 0]  # 0 is the fill value of L2A products
        if s.size:
            tops.append(quantile_sorted(s, 0.99))
            floors.append(quantile_sorted(s, 0.001))
            dark = max(dark, float(np.searchsorted(s, S2_NO_OFFSET_DN)) / s.size)
    if not tops or max(tops) <= 2:
        return 1.0, 0.0, None, "reflectance"
    floor = min(floors)
    offset, red = _red_of_plants(*plants) if plants else (None, math.nan)
    if offset is not None:
        says = f"dense vegetation, which absorbs red light, has red values from {red:,.0f}"
        if offset:
            return 1 / S2_SCALE, -S2_OFFSET_DN / S2_SCALE, (
                f"Band values look like Sentinel-2 L2A digital numbers with the processing-baseline offset (products since January 2022): {says}, a few hundred "
                "above 1000, so reflectance = (DN − 1000) / 10,000. Without removing it, normalised-difference indices shrink towards 0."), "s2-offset"
        return 1 / S2_SCALE, 0.0, (f"Band values look like reflectance × 10,000 (as in Sentinel-2 L2A) and were divided by 10,000; {says}, below 1000, "
                                   "so they carry no processing-baseline offset."), "s2"
    if dark > S2_NO_OFFSET_SHARE:
        return 1 / S2_SCALE, 0.0, ("Band values look like reflectance × 10,000 (as in Sentinel-2 L2A) and were divided by 10,000; values far below 1000 occur, "
                                   "so they carry no processing-baseline offset."), "s2"
    if floor < S2_OFFSET_DN + S2_DARK_DN and _dark_places(samples):
        return 1 / S2_SCALE, -S2_OFFSET_DN / S2_SCALE, (
            f"Band values look like Sentinel-2 L2A digital numbers with the processing-baseline offset (products since January 2022): the darkest "
            f"surfaces sit at {floor:,.0f}, near 1000, where water and shadow fall once 1000 is added, so reflectance = (DN − 1000) / 10,000. "
            "Without removing it, normalised-difference indices shrink towards 0."), "s2-offset"
    return 1 / S2_SCALE, 0.0, (
        f"Band values look like reflectance × 10,000 and were divided by 10,000. Whether they carry the 2022 processing-baseline offset (−1000) cannot "
        f"be told from this scene (its darkest values are {floor:,.0f}: too little dense vegetation, water or deep shadow to judge by)."), "s2-unknown"


def _dark_places(samples: list[np.ndarray]) -> bool:
    """Whether enough of the image is as dark as water or deep shadow in every band, once 1000 has been added."""
    if len({a.shape for a in samples}) > 1:
        return False
    seen, dark = np.ones(samples[0].shape, dtype=bool), np.ones(samples[0].shape, dtype=bool)
    with np.errstate(invalid="ignore"):
        for a in samples:
            seen &= a > 0
            dark &= a <= S2_OFFSET_DN + S2_DARK_DN
    n = int(seen.sum())
    return n >= S2_DARK_MIN_CELLS and int((seen & dark).sum()) >= S2_DARK_SHARE * n


@dataclass
class IndexPlan:
    """A spectral index ready to compute on any rows of a raster."""

    d: IndexDef
    idx: list[int]
    scale: float
    notes: list[str]
    offset: float = 0.0
    kind: str = "reflectance"  # how the band values were turned into reflectance (reflectance_scale)
    by_hand: str = ""  # the note on that, when the person set it

    def compute(self, arrays: list[np.ndarray]) -> np.ndarray:
        return self.compute_counted(arrays)[0]

    def compute_counted(self, arrays: list[np.ndarray]) -> tuple[np.ndarray, int, list[float]]:
        """The index, how many cells were fill, and the fill values found: every band it uses at the same fill value (rio.fill_cells). Without a
        declared no-data value such cells would read as real values (NDVI 0 at −9999, EVI and SAVI 0 at 0), so they are
        no data."""
        fill, values = fill_cells(arrays)
        b = {r: a.astype(np.float64) * self.scale + self.offset for r, a in zip(self.d.needs, arrays, strict=True)}
        with np.errstate(all="ignore"):
            out = self.d.compute(b)
        out = np.where(np.isfinite(out) & ~fill, out, np.nan).astype(np.float32)
        return out, int(fill.sum()), values

    def rows(self, raster: Raster, r0: int, r1: int) -> np.ndarray:
        return self.compute(raster.read_rows(self.idx, r0, r1))

    def rows_counted(self, raster: Raster, r0: int, r1: int) -> tuple[np.ndarray, int, list[float]]:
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
    scale, offset, note, kind = raster_scale(raster, sample, bands)
    if note and (kind != "s2" or d.needs_reflectance or raster.s2_offset != "auto"):
        notes.append(note)
    band_text = ", ".join(f"band {i + 1} = {r.upper()}" for r, i in zip(d.needs, idx, strict=True))
    notes.insert(0, f"{d.short} = {d.formula} ({d.reference}); {band_text}. {d.reading}")
    return IndexPlan(d, idx, scale, notes, offset, kind, by_hand=(note or "") if raster.s2_offset != "auto" else "")


def compute_index_grid(raster: Raster, index: str, bands: dict) -> tuple[Grid, list[str]]:
    """The index on the whole analysis grid (scale decided from the whole grid)."""
    d = index_def(index)
    if missing_bands(index, bands):
        plan_index(raster, index, bands, sample=[])  # raises the missing-bands message
    grids = raster.read_bands([int(bands[r]) for r in d.needs])
    plan = plan_index(raster, index, bands, sample=[g.data for g in grids])
    g0 = grids[0]
    return Grid(g0.width, g0.height, plan.compute([g.data for g in grids]), g0.resample_factor), plan.notes
