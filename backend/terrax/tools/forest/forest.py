"""Forest-loss estimation.

1. Two-date NDVI differencing: forest = NDVI(before) ≥ forest threshold; loss =
   forest pixels whose ΔNDVI = NDVI(after) − NDVI(before) is at or below the loss
   threshold. Gain = non-forest pixels that rise by at least the same magnitude.
   With images in between (for example one per year), loss is a drop of the
   threshold or more from any image to the next one with data at the pixel, so
   a clearing that regrows before the last date (shifting cultivation) still
   counts; gain still compares the first and last image. By default a drop must
   last: the next image with data must still be the threshold below the value
   before the drop, so a one-image dip (unmasked cloud or haze) is not loss; a
   drop into the last image has nothing after it and counts as it is.
2. Hansen et al. (2013) Global Forest Change "lossyear", with an optional
   "treecover2000" layer to define the baseline forest.
3. Burn severity from the differenced Normalized Burn Ratio, dNBR = NBR(pre) −
   NBR(post), classed with the USGS FIREMON ranges (Key & Benson 2006).

Patches smaller than a minimum mapping unit can be removed (8-connected), and
loss/burn patches are exported as polygons.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, TypedDict

import numpy as np

from ...processing.indices import IndexPlan, all_told, plan_index
from ...processing.patches import apply_mmu, label_patches, patch_areas, patches_to_geojson
from ...processing.rio import Raster, ground_geometry, same_grid
from ...processing.stats import fmt
from ...processing.tiles import Strip, StripPlan, class_totals
from ...processing.zonal import clip_note


class ChangeClass(TypedDict):
    id: int
    label: str
    color: list[int]


class BurnClass(ChangeClass):
    upTo: float  # dNBR upper bound (exclusive)


CHANGE_CLASSES: list[ChangeClass] = [
    {"id": 1, "label": "Stable forest", "color": [46, 125, 72]},
    {"id": 2, "label": "Forest loss", "color": [229, 72, 77]},
    {"id": 3, "label": "Non-forest", "color": [58, 72, 88]},
    {"id": 4, "label": "Vegetation gain", "color": [126, 211, 132]},
]
BURN_CLASSES: list[BurnClass] = [
    {"id": 1, "label": "Enhanced regrowth, high (< −0.25)", "upTo": -0.25, "color": [122, 135, 55]},
    {"id": 2, "label": "Enhanced regrowth, low (−0.25 to −0.1)", "upTo": -0.1, "color": [172, 190, 77]},
    {"id": 3, "label": "Unburned (−0.1 to 0.1)", "upTo": 0.1, "color": [10, 224, 66]},
    {"id": 4, "label": "Low severity (0.1 to 0.27)", "upTo": 0.27, "color": [255, 247, 11]},
    {"id": 5, "label": "Moderate-low severity (0.27 to 0.44)", "upTo": 0.44, "color": [255, 175, 56]},
    {"id": 6, "label": "Moderate-high severity (0.44 to 0.66)", "upTo": 0.66, "color": [255, 100, 27]},
    {"id": 7, "label": "High severity (≥ 0.66)", "upTo": float("inf"), "color": [164, 31, 214]},
]
#: Classes left clear on the web map, so only change is painted over the basemap (the picture and the report keep them):
#: stable forest and non-forest, or unburned.
MAP_CLEAR: dict[str, tuple[int, ...]] = {"ndvi": (1, 3), "hansen": (1, 3), "burn": (3,)}
NO_UNITS = "The CRS has no ground units TerraX can use, so results are in pixels only."


def is_loss_class(mode: str, classes: np.ndarray) -> np.ndarray:
    return classes >= 4 if mode == "burn" else classes == 2


class _Totals:
    """Cells and area per class code of a finished class map."""

    def __init__(self, plan: StripPlan, classes: np.ndarray, n_classes: int = 8):
        self.geo = plan.geo
        self.counts, self.areas = class_totals(classes, plan.geo.cell_area if plan.geo else None, n_classes, plan.row_blocks())

    def unit(self, *codes: int) -> dict:
        px = int(sum(self.counts[c] for c in codes))
        return {"ha": float(sum(self.areas[c] for c in codes)) / 10_000 if self.areas is not None else None, "pixels": px}


def _patch_step(mode, classes, plan: StripPlan, replace_with, mmu_ha, notes) -> dict | None:
    target = is_loss_class(mode, classes)
    if not plan.geo:
        if mmu_ha > 0:
            notes.append("The minimum mapping unit was not applied: the CRS has no ground units.")
        return None
    rows = plan.geo.cell_area
    removed = {"ha": 0.0, "pixels": 0}
    removed_patches = 0
    if mmu_ha > 0:
        m = apply_mmu(classes, target, replace_with, mmu_ha * 10_000, rows)
        removed = {"ha": m["removedArea"] / 10_000, "pixels": m["removedPixels"]}
        removed_patches = m["removedPatches"]
        count, largest = m["keptCount"], m["keptLargest"]
        what = "burned" if mode == "burn" else "loss"
        into = "unburned" if mode == "burn" else "stable forest"
        extra = "" if mode == "burn" else " (FAO’s forest definition uses 0.5 ha)"
        notes.append(f"Minimum mapping unit {mmu_ha:g} ha: {removed_patches:,} {what} patches smaller than this (8-connected pixels) were reclassified as {into}{extra}.")
    else:
        labels, n = label_patches(target)
        area = patch_areas(labels, n, rows)
        count, largest = n, float(area[1:].max()) if n else 0.0
    return {"count": count, "largest": {"ha": largest / 10_000, "pixels": 0}, "mmuHa": mmu_ha, "removedPatches": removed_patches, "removedArea": removed}


#: Values that exports write where there is no data, without always declaring it; −3000 is MODIS's, in NDVI × 10,000.
FILLS = (-9999.0, -99999.0, -32768.0, -32767.0, -3.4028234663852886e38)
MODIS_FILL = -3000.0


def index_storage(r: Raster) -> tuple[float, tuple[float, ...]]:
    """How a single band holds its index: the factor to −1…1, and the undeclared fill values in it. An index kept as whole numbers
    is × 10,000 (as MODIS NDVI products are); it needs negative numbers too, so unsigned reflectance is not taken for one."""
    (v,) = r.overview([0])
    v = v[np.isfinite(v)]
    fills = tuple(f for f in FILLS if (v == np.float32(f)).any())
    v = v[~np.isin(v, np.array(fills, np.float32))]
    if r.meta.dtype in ("int16", "int32") and v.size:
        modis = (MODIS_FILL,) if (v == MODIS_FILL).any() else ()
        rest = v[v != MODIS_FILL]
        if rest.size and 1000 < np.abs(rest).max() <= 10_000:
            return 1e-4, fills + modis
    return 1.0, fills


class _Values:
    """Reads one per-pixel value (a band, or a spectral index) for any rows of a raster."""

    def __init__(self, raster: Raster, bands: dict, index: str, roles: tuple[str, str]):
        self.raster = raster
        if raster.meta.bands == 1:
            self.plan: IndexPlan | None = None
            self.scale, self.fills = index_storage(raster)
            self.note = f"{raster.meta.filename}: single band read as {index.upper()}" + (" × 10,000 and divided by 10,000." if self.scale != 1 else ".")
            if self.fills:
                self.note += f" It declares no no-data value for {', '.join(f'{f:g}' for f in self.fills)}, which was taken as no data."
        else:
            self.plan = plan_index(raster, index, bands)
            a, b = roles
            labels = {"nir": "NIR", "red": "red", "swir2": "SWIR2"}
            self.note = f"{raster.meta.filename}: {index.upper()} from band {int(bands[a]) + 1} ({labels[a]}) and band {int(bands[b]) + 1} ({labels[b]})."
            self.note = " ".join([self.note, *self.plan.notes[1:]])  # how the stored numbers were read, when the index depends on it

    def rows(self, r0: int, r1: int) -> np.ndarray:
        if self.plan is None:
            (v,) = self.raster.read_rows([0], r0, r1)
            if self.fills:
                v[np.isin(v, np.array(self.fills, np.float32))] = np.nan
            return v * np.float32(self.scale) if self.scale != 1 else v
        return self.plan.rows(self.raster, r0, r1)


def _out_of_range(a: np.ndarray, lo: float = -1.001, hi: float = 1.001, every: int = 7) -> tuple[int, int]:
    """(values outside lo…hi, values checked) in a sample of every `every`-th finite value of a strip."""
    v = a.ravel()[::every]
    v = v[np.isfinite(v)]
    return int(((v < lo) | (v > hi)).sum()), int(v.size)


def _clip_rows(st: Strip, *arrays: np.ndarray | None) -> int:
    if st.inside is None:
        return 0
    for a in arrays:
        if a is not None:
            a[~st.inside] = np.nan
    return int(st.inside.sum())


#: Change histograms: 0.05-wide bins from −1 to 1; values beyond fall into the end bins.
HIST_EDGES = np.round(np.arange(-1.0, 1.0001, 0.05), 2)


def _histogram(v: np.ndarray) -> np.ndarray:
    return np.histogram(np.clip(v, -1.0, 1.0), bins=HIST_EDGES)[0]


def _change_on_target(st: Strip, width: int, target: np.ndarray, d: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Grid indices and change values of a strip's loss (or burned) cells, kept for the per-patch means."""
    return np.flatnonzero(target) + st.r0 * width, d[target].astype(np.float32)


#: The forest threshold is moved this far either way to see how much the loss depends on it.
SENSITIVITY_STEP = 0.1
#: Warn when the loss at a nearby threshold differs from the chosen one by more than this share.
SENSITIVITY_WARN = 0.25


def _nearby_thresholds(thr: float) -> list[float]:
    return [round(max(-1.0, thr - SENSITIVITY_STEP), 4), thr, round(min(1.0, thr + SENSITIVITY_STEP), 4)]


def _cells(st: Strip, m: np.ndarray) -> tuple[float, float]:
    """(cells, m²) of a strip mask."""
    return float(m.sum()), float((m.sum(axis=1) * st.area).sum()) if st.area is not None else np.nan


def _sensitivity(thresholds: list[float], sums: np.ndarray, thr: float, notes: list[str], coverage: dict) -> dict:
    """Loss (before the minimum mapping unit) at the forest threshold and 0.1 either side, and a warning when it swings."""
    rows: list[dict[str, Any]] = [{"forestThreshold": ft, "pixels": int(s[0]), "ha": None if np.isnan(s[1]) else float(s[1]) / 10_000} for ft, s in zip(thresholds, sums, strict=True)]
    base = rows[1]["pixels"]
    swing = max(abs(r["pixels"] - base) for r in (rows[0], rows[2])) / base if base else 0.0
    out: dict = {"rows": rows, "swing": swing}
    area = lambda r: f"{r['ha']:,.1f} ha" if r["ha"] is not None else f"{r['pixels']:,} px"
    text = "; ".join(f"forest NDVI ≥ {r['forestThreshold']:g}: {area(r)}" for r in rows)
    if swing > SENSITIVITY_WARN:
        out["warning"] = (f"The loss depends strongly on the forest threshold: moving it by {SENSITIVITY_STEP:g} changes the loss by up to {swing * 100:.0f} % ({text}; "
                          "before the minimum mapping unit). Green crops or pasture are probably being counted as forest at some thresholds. Use a forest map for the "
                          "start (Forest at the start: tree cover or ESA WorldCover) and check a sample of points before reporting this area.")
        notes.insert(0 if "warning" not in coverage else 1, out["warning"])
    else:
        notes.append(f"Loss at nearby forest thresholds (before the minimum mapping unit): {text}.")
    return out


#: Below this share of the area with clear data on both dates, the result says plainly that it covers only part of the area.
COVERAGE_WARN = 0.9


def _tally(st: Strip, b: np.ndarray, a: np.ndarray) -> np.ndarray:
    """Cells and m² of the strip's area, and of it with data on the earlier image, the later one and both: a (4, 2) array."""
    area = np.ones(b.shape, dtype=bool) if st.inside is None else st.inside
    fb, fa = np.isfinite(b) & area, np.isfinite(a) & area
    out = np.zeros((4, 2))
    for i, m in enumerate((area, fb, fa, fb & fa)):
        out[i, 0] = m.sum()
        out[i, 1] = (m.sum(axis=1) * st.area).sum() if st.area is not None else np.nan
    return out


def _coverage(tallies: list[np.ndarray], notes: list[str], clipped: bool, images: tuple[str, str] = ("earlier image", "later image"),
              measured: str = "forest, loss and gain are") -> dict:
    """The area compared and how much of it had data; a note (first, when the share is low) for the report."""
    s = np.sum(tallies, axis=0)
    unit = lambda i: {"pixels": int(s[i, 0]), "ha": None if np.isnan(s[i, 1]) else float(s[i, 1]) / 10_000}
    cov: dict[str, Any] = {"area": unit(0), "before": unit(1), "after": unit(2), "both": unit(3)}
    n = s[0, 0]
    col = 0 if np.isnan(s[0, 1]) else 1  # shares of the land where its area is known: cells of a grid in degrees differ in size
    share = {k: (float(s[i, col] / s[0, col]) if n else 0.0) for i, k in ((1, "before"), (2, "after"), (3, "both"))}
    cov["share"] = share
    where = "inside the boundary" if clipped else "of the image"
    pct = lambda v: f"{v * 100:.1f} %"
    text = (f"{pct(share['both'])} {where} had data on both dates ({images[0]} {pct(share['before'])}, {images[1]} {pct(share['after'])}); "
            f"{measured} measured only there.")
    if share["both"] < COVERAGE_WARN:
        cov["warning"] = (f"Only {text} The rest has no data on one or both images: clouds or cloud shadow masked out, or pixels outside the exported "
                          "region (for example around a clipped polygon). Use dates with fewer clouds, a longer period for the composite, or a boundary "
                          "that matches the exported area.")
        notes.insert(0, cov["warning"])
    else:
        notes.insert(1 if clipped else 0, text[0].upper() + text[1:])  # after the boundary note
    return cov


def _finish(plan: StripPlan, notes: list[str], inside: int) -> None:
    plan.check_overlap(inside)
    if plan.boundary:
        notes.insert(0, clip_note(plan.boundary, inside))
    notes.append(plan.geo.note if plan.geo else NO_UNITS)
    if plan.raster.resample_factor > 1:
        notes.append(f"Areas were computed on a resampled grid (each cell = {fmt(plan.raster.resample_factor, 3)} original pixels); cell areas were scaled to match.")


def _range_error(counts: list[tuple[int, int]], name: str, what: str, hint: str) -> None:
    bad, n = sum(c[0] for c in counts), sum(c[1] for c in counts)
    if n and bad / n > 0.01:
        raise ValueError(f"{name} has values outside −1…1, so it does not look like {what}. {hint}")


#: Measured here on the DISFOR places (people's labels on Sentinel-2 series, Europe, 2017 to 2024) with forest NDVI ≥ 0.5 and a drop of 0.2.
MISSED = ("A drop in NDVI misses part of the loss: thinned or damaged forest (storms, insects) often stays green, and cleared land greens up again as plants regrow, "
          "so the further apart the images, the more is missed. The loss given here is more likely too small than too large.")
MISSED_MEASURED = (" In a test on places in Europe labelled by people (DISFOR), these limits found 68 % of the losses between one summer and the next, 61 % over three years, "
                   "44 % over five and 28 % over seven. Tropical forest was not tested.")


def analyze_ndvi_change(before: Raster, before_bands: dict, after: Raster, after_bands: dict, forest_thr: float, loss_thr: float, boundary=None, mmu_ha: float = 0,
                        baseline=None, between: list[tuple[Raster, dict]] | None = None, lasting: bool = True) -> dict:
    """NDVI change. Forest at the start is NDVI ≥ `forest_thr` on the earlier image, or, with a `baseline`
    (baseline.py), that map's forest; loss is ΔNDVI ≤ `loss_thr` on forest.

    `between`: images dated between the two (in date order, with their bands). Loss is then a drop of `loss_thr`
    or more from any image to the next one with data at the pixel; a pixel needs data on the first and last image.
    With `lasting`, a drop counts only if the next image with data after it is still `loss_thr` or more below the
    value before the drop; a drop into the last image cannot be checked and counts.
    """
    between = between or []
    if not same_grid(before.meta, after.meta):
        raise ValueError(f"The two images are on different grids ({before.meta.width}×{before.meta.height} vs {after.meta.width}×{after.meta.height}, or different extents or CRS). Export both dates with the same region, scale and CRS so pixels line up.")
    for r, _ in between:
        if not same_grid(before.meta, r.meta):
            raise ValueError(f"{r.meta.filename} is on a different grid from {before.meta.filename} ({r.meta.width}×{r.meta.height} vs {before.meta.width}×{before.meta.height}, or a different extent or CRS). Export every date with the same region, scale and CRS so pixels line up.")
    if loss_thr >= 0:
        raise ValueError("The loss threshold must be negative (a drop in NDVI).")
    vb, va, *vm = all_told([(before, before_bands), (after, after_bands), *between], lambda x: _Values(x[0], x[1], "ndvi", ("nir", "red")))
    plan = StripPlan(before, boundary)
    classes = np.zeros((plan.height, plan.width), dtype=np.uint8)
    # Step (1 = first image to the next) of each loss cell's first drop, when there are images in between.
    steps = np.zeros((plan.height, plan.width), dtype=np.uint8) if between else None
    # Of those, the cells without data on the image before the drop was seen: the loss may belong to an earlier step.
    unseen = np.zeros((plan.height, plan.width), dtype=bool) if between else None

    thresholds = _nearby_thresholds(forest_thr) if baseline is None else []

    def work(st: Strip) -> tuple[int, float, int, tuple[int, int], tuple[int, int], np.ndarray, np.ndarray, tuple[np.ndarray, np.ndarray], np.ndarray, list[tuple[int, int]], list[tuple[float, float]]]:
        b, a = vb.rows(st.r0, st.r1), va.rows(st.r0, st.r1)
        mids = [v.rows(st.r0, st.r1) for v in vm]
        rb, ra = _out_of_range(b), _out_of_range(a)
        rm = [_out_of_range(m) for m in mids]
        inside = _clip_rows(st, b, a)
        # Compare in float64, as JavaScript did, so values exactly on a threshold are classed the same way.
        v0, v1 = b.astype(np.float64), a.astype(np.float64)
        valid = np.isfinite(v0) & np.isfinite(v1)
        if baseline is not None:
            valid &= baseline.known[st.rows]
        d = np.where(valid, v1 - v0, 0)
        c = np.zeros(v0.shape, dtype=np.uint8)
        forest = valid & (baseline.forest[st.rows] if baseline is not None else (v0 >= forest_thr))
        gain = valid & ~forest & (d >= -loss_thr)
        c[forest] = 1
        drop = d  # the change that makes a loss cell: the two-date ΔNDVI, or each cell's largest step drop
        on_forest: list[tuple[float, float]] = []  # starting forest, and the part of it with data on each later image
        if steps is None or unseen is None:
            c[forest & (d <= loss_thr)] = 2
        else:
            series = [m.astype(np.float64) for m in mids] + [v1]
            # The next value with data after each image (NaN after the last), for checking that a drop lasts.
            later = [np.full(v0.shape, np.nan)]
            for nxt in reversed(series[1:]):
                later.insert(0, np.where(np.isfinite(nxt), nxt, later[0]))
            prev, drop, first = v0.copy(), np.zeros(v0.shape), np.zeros(v0.shape, dtype=np.uint8)
            gap, blind = np.zeros(v0.shape, dtype=bool), np.zeros(v0.shape, dtype=bool)  # no data on the image before; where a first drop followed such a gap
            on_forest = [_cells(st, forest), *(_cells(st, forest & np.isfinite(x)) for x in series)]
            for k, (nxt, after_it) in enumerate(zip(series, later, strict=True), start=1):
                seen = valid & np.isfinite(nxt)
                step = np.where(seen, nxt - prev, 0)
                if lasting:
                    stays = ~np.isfinite(after_it) | (after_it - prev <= loss_thr)
                    step = np.where(stays, step, 0)
                new = (first == 0) & forest & (step <= loss_thr)
                first[new] = k
                blind |= new & gap
                gap = ~np.isfinite(nxt)
                drop = np.minimum(drop, step)
                prev = np.where(seen, nxt, prev)
            c[forest & (first > 0)] = 2
            steps[st.rows] = np.where(c == 2, first, 0)
            unseen[st.rows] = blind
        c[gain] = 4
        c[valid & ~forest & ~gain] = 3
        classes[st.rows] = c
        nearby = np.array([_cells(st, valid & (v0 >= ft) & (drop <= loss_thr)) for ft in thresholds]).reshape(len(thresholds), 2)
        return int(valid.sum()), float(d[valid].sum()), inside, rb, ra, _tally(st, b, a), _histogram(d[forest]), _change_on_target(st, plan.width, c == 2, drop), nearby, rm, on_forest

    parts = plan.map(work)
    for i, (r, _) in enumerate(between):
        _range_error([p[9][i] for p in parts], r.meta.filename, "NDVI", "For multi-band imagery, assign the red and NIR bands.")
    _range_error([p[3] for p in parts], before.meta.filename, "NDVI", "For multi-band imagery, assign the red and NIR bands.")
    _range_error([p[4] for p in parts], after.meta.filename, "NDVI", "For multi-band imagery, assign the red and NIR bands.")
    n_valid = sum(p[0] for p in parts)
    sum_d = sum(p[1] for p in parts)
    if baseline is None:
        rule = f"NDVI ≥ {forest_thr:g}"
        standard = forest_thr == 0.5 and loss_thr == -0.2 and not between
        notes = [vb.note, va.note,
                 f"Forest is NDVI ≥ {forest_thr:g} on the earlier image; loss is a drop of {abs(loss_thr):g} or more (ΔNDVI ≤ {loss_thr:g}); gain is a rise of at least {abs(loss_thr):g} on non-forest.",
                 "NDVI thresholds are a proxy for forest: they do not apply the FAO definition (≥ 10 % canopy cover, trees ≥ 5 m, ≥ 0.5 ha). A tree-cover, canopy height or class map "
                 "gives a better start.",
                 MISSED + (MISSED_MEASURED if standard else ""),
                 "Seasonal leaf fall, clouds, haze or different sensors can look like loss, so compare images from the same season and check hotspots "
                 "against high-resolution imagery."]
    else:
        rule = baseline.rule
        notes = [vb.note, va.note, *baseline.notes,
                 f"Loss is a drop in NDVI of {abs(loss_thr):g} or more (ΔNDVI ≤ {loss_thr:g}) on that forest; gain is a rise of at least {abs(loss_thr):g} on non-forest. "
                 "Seasonal leaf fall, clouds, haze or different sensors can look like loss, so compare images from the same season.", MISSED]
    _finish(plan, notes, sum(p[2] for p in parts))
    coverage = _coverage([p[5] for p in parts], notes, boundary is not None)
    sensitivity = _sensitivity(thresholds, np.sum([p[8] for p in parts], axis=0), forest_thr, notes, coverage) if thresholds else None
    if between:
        notes += [v.note for v in vm]
        notes.append(f"Loss is a drop of {abs(loss_thr):g} or more from any image to the next one with data at the pixel ({len(between) + 1} steps through "
                     f"{len(between)} image{'s' if len(between) > 1 else ''} in between), so a clearing that regrew before the last image still counts, but a slow decline spread over several steps can be missed. "
                     + ("A drop counts only if it lasts: the next image with data is still "
                        f"{abs(loss_thr):g} or more below the value before the drop, so a one-image dip (cloud or haze the mask missed) is not loss, but neither is a clearing "
                        "that regrew that much by the next image; a drop into the last image cannot be checked and counts. "
                        if lasting else "Every drop counts, so one hazy or cloud-edged image in the series can add false loss. ")
                     + "Gain compares the first and last image only. The patch table's mean change is each cell's largest counted drop.")
    patches = _patch_step("ndvi", classes, plan, 1, mmu_ha, notes)
    t = _Totals(plan, classes)
    by_step: list[dict[str, Any]] | None = None
    if steps is not None and unseen is not None:
        steps[classes != 2] = 0  # loss patches below the minimum mapping unit are stable forest now
        names = [before.meta.filename, *(r.meta.filename for r, _ in between), after.meta.filename]
        per = _Totals(plan, steps, len(names))
        early = _Totals(plan, np.where(unseen, steps, 0).astype(np.uint8), len(names))
        seen = np.sum([p[10] for p in parts], axis=0)  # cells and area: the starting forest, then its part with data on each later image
        col = 0 if np.isnan(seen[0, 1]) else 1
        by_step = [{"from": names[k - 1], "to": names[k], "maybeEarlier": early.unit(k), "forestSeen": float(seen[k, col] / seen[0, col]) if seen[0, col] else 0.0} | per.unit(k)
                   for k in range(1, len(names))]
        hidden = sum(s["maybeEarlier"]["pixels"] for s in by_step)
        if hidden:
            notes.append(f"{format_area(early.unit(*range(1, len(names))))} of the loss may have been lost in an earlier step than the table shows: these places had no data (cloud) on the image "
                         "before the one that shows the loss first, so the year is not certain. The total is not affected. A step with little forest in view shows little loss for that reason alone.")
    return {"mode": "ndvi", "coverage": coverage, "sensitivity": sensitivity, "histogram": _hist_result([p[6] for p in parts], "ΔNDVI on forest at the start"),
            "_change": _joined([p[7] for p in parts]), "forestThreshold": forest_thr if baseline is None else None, "forestRule": rule, "lossThreshold": loss_thr, "forestBefore": t.unit(1, 2), "loss": t.unit(2),
            "gain": t.unit(4), "validPixels": n_valid, "meanDelta": sum_d / n_valid if n_valid else None,
            "classes": classes, "width": plan.width, "height": plan.height, "patches": patches, "notes": notes, "lossBySteps": by_step}


def analyze_hansen(loss_year: Raster, tree_cover: Raster | None, canopy_thr: float, boundary=None, mmu_ha: float = 0) -> dict:
    if tree_cover and not same_grid(loss_year.meta, tree_cover.meta):
        raise ValueError("The lossyear and treecover2000 files are on different grids. Download the same Hansen tile for both.")
    last = datetime.now(UTC).year - 2000
    order = " The lossyear layer goes first and treecover2000 second: check that they are not in the wrong order." if tree_cover else ""

    def called(r: Raster, this: str, other: str) -> bool:
        return this in r.meta.filename.lower() and other not in r.meta.filename.lower()

    if called(loss_year, "treecover2000", "lossyear") or (tree_cover and called(tree_cover, "lossyear", "treecover2000")):
        raise ValueError(f"{loss_year.meta.filename} was given as the Hansen lossyear layer.{order or ' Its name says that it is treecover2000.'}")
    zero = [r.meta.filename for r in (loss_year, tree_cover) if r and r.meta.nodata == 0]
    for r in (loss_year, tree_cover):
        if r and r.meta.nodata == 0:
            r.meta.nodata = None
    plan = StripPlan(loss_year, boundary)
    classes = np.zeros((plan.height, plan.width), dtype=np.uint8)
    years = np.zeros((plan.height, plan.width), dtype=np.uint8)

    def work(st: Strip) -> tuple[int, int, int]:
        ly = loss_year.read_rows([0], st.r0, st.r1)[0]
        tc = tree_cover.read_rows([0], st.r0, st.r1)[0] if tree_cover else None
        s = ly[np.isfinite(ly)]
        odd = int(((s != np.round(s)) | (s < 0) | (s > last)).sum())
        inside = _clip_rows(st, ly, tc)
        v = ly.astype(np.float64)
        present = np.isfinite(v)
        if tc is not None:
            cover = tc.astype(np.float64)
            none = np.isfinite(cover) & ((cover < 0) | (cover > 100))  # a code for water or a gap
            codes = int((none & present).sum())
            present &= np.isfinite(cover) & ~none
            forest = present & (cover >= canopy_thr)
        else:
            forest, codes = present, 0
        c = np.zeros(v.shape, dtype=np.uint8)
        c[present & ~forest] = 3
        c[forest] = 1
        c[forest & (np.nan_to_num(v) >= 1)] = 2
        classes[st.rows] = c
        years[st.rows] = np.clip(np.nan_to_num(v), 0, 255).astype(np.uint8)
        return inside, odd, codes

    parts = plan.map(work)
    inside = sum(p[0] for p in parts)
    if any(p[1] for p in parts):
        raise ValueError(f"{loss_year.meta.filename} does not look like a Hansen lossyear layer (values should be whole numbers 0–{last}).{order}")
    mmu_notes: list[str] = []
    plan.check_overlap(inside)
    patches = _patch_step("hansen", classes, plan, 1, mmu_ha, mmu_notes)
    t = _Totals(plan, classes)
    by_year = _loss_by_year(plan, classes, years)
    notes = ["Hansen et al. (2013), Science 342:850–853, Global Forest Change: lossyear = year of stand-replacing tree-cover loss (1 = 2001).",
             f"Baseline forest = treecover2000 ≥ {canopy_thr:g} % canopy (Global Forest Watch commonly uses 30 %). Only loss inside the baseline is counted." if tree_cover is not None
             else "No treecover2000 layer was given, so every lossyear pixel counts and no baseline forest area or percentage is reported.",
             '"Loss" includes harvest, fire, storm and disease, not only deforestation; year-to-year comparisons across the whole record are affected by algorithm updates (see the GFC version notes).']
    codes = sum(p[2] for p in parts)
    if codes and tree_cover:
        notes.append(f"{tree_cover.meta.filename} holds {codes:,} cells with values outside 0 to 100, which are no tree cover (such codes mark water or gaps). They were taken as no data.")
    if zero:
        notes.append(f"{' and '.join(zero)} declare{'s' if len(zero) == 1 else ''} 0 as no data. In these layers 0 means no loss (lossyear) or no trees (treecover2000), so it was read as that.")
    _finish(plan, notes, inside)
    notes += mmu_notes
    return {"mode": "hansen", "canopyThreshold": canopy_thr if tree_cover is not None else None, "baseline": t.unit(1, 2) if tree_cover is not None else None,
            "totalLoss": t.unit(2), "byYear": by_year, "classes": classes, "_years": years, "width": plan.width, "height": plan.height, "patches": patches, "notes": notes}


def _loss_by_year(plan: StripPlan, classes: np.ndarray, years: np.ndarray) -> list[dict]:
    """Loss cells and area per Hansen loss year (after the minimum mapping unit)."""
    counts = np.zeros(256, dtype=np.int64)
    areas = np.zeros(256)
    w = plan.width
    for b in plan.row_blocks():
        lost = classes[b] == 2
        y = years[b][lost]
        counts += np.bincount(y, minlength=256)
        if plan.geo:
            areas += np.bincount(y, weights=np.repeat(plan.geo.cell_area[b], w)[lost.ravel()], minlength=256)
    return [{"year": 2000 + int(y), "area": {"ha": float(areas[y]) / 10_000 if plan.geo else None, "pixels": int(counts[y])}} for y in np.flatnonzero(counts)]


def analyze_burn(pre: Raster, pre_bands: dict, post: Raster, post_bands: dict, boundary=None, mmu_ha: float = 0) -> dict:
    if not same_grid(pre.meta, post.meta):
        raise ValueError("The pre- and post-fire images are on different grids. Export both with the same region, scale and CRS so pixels line up.")
    vb, va = all_told([(pre, pre_bands), (post, post_bands)], lambda x: _Values(x[0], x[1], "nbr", ("nir", "swir2")))
    plan = StripPlan(pre, boundary)
    classes = np.zeros((plan.height, plan.width), dtype=np.uint8)

    def work(st: Strip) -> tuple[int, float, int, tuple[int, int], tuple[int, int], np.ndarray, np.ndarray, tuple[np.ndarray, np.ndarray]]:
        b, a = vb.rows(st.r0, st.r1), va.rows(st.r0, st.r1)
        rb, ra = _out_of_range(b), _out_of_range(a)
        inside = _clip_rows(st, b, a)
        pre_v, post_v = b.astype(np.float64), a.astype(np.float64)
        valid = np.isfinite(pre_v) & np.isfinite(post_v)
        d = np.where(valid, pre_v - post_v, np.nan)
        c = np.zeros(d.shape, dtype=np.uint8)
        lower = -np.inf
        for k in BURN_CLASSES:
            c[valid & (d >= lower) & (d < k["upTo"])] = k["id"]
            lower = k["upTo"]
        classes[st.rows] = c
        return int(valid.sum()), float(d[valid].sum()), inside, rb, ra, _tally(st, b, a), _histogram(d[valid]), _change_on_target(st, plan.width, c >= 4, d)

    parts = plan.map(work)
    hint = "For multi-band imagery, assign the NIR and SWIR2 bands."
    _range_error([p[3] for p in parts], pre.meta.filename, "NBR", hint)
    _range_error([p[4] for p in parts], post.meta.filename, "NBR", hint)
    n_valid = sum(p[0] for p in parts)
    notes = [vb.note, va.note,
             "dNBR = NBR(pre-fire) − NBR(post-fire), NBR = (NIR − SWIR2) / (NIR + SWIR2); classes follow the USGS FIREMON ranges (Key & Benson 2006): low severity from 0.10, moderate-low from 0.27, moderate-high from 0.44, high from 0.66.",
             "“Burned” here means a change the size of a burn, whatever its cause. Clear-cuts, storms, insects and harvests lower NBR too: in a test on places in Europe labelled by people "
             "(DISFOR), dNBR ≥ 0.1 held for 174 of 175 wildfires, but also for 202 of 205 clear-cuts and 111 of 134 storm-damaged places. Make sure that there was a fire, and use a boundary around it.",
             "These thresholds are generic: severity depends on pre-fire vegetation, and field plots (Composite Burn Index) are needed to calibrate them locally. Use cloud- and smoke-free images from the same season, ideally within a year of the fire."]
    _finish(plan, notes, sum(p[2] for p in parts))
    coverage = _coverage([p[5] for p in parts], notes, boundary is not None, ("pre-fire image", "post-fire image"), "burn severity is")
    patches = _patch_step("burn", classes, plan, 3, mmu_ha, notes)
    t = _Totals(plan, classes)
    return {"mode": "burn", "coverage": coverage, "histogram": _hist_result([p[6] for p in parts], "dNBR"), "_change": _joined([p[7] for p in parts]), "classAreas": [t.unit(k["id"]) for k in BURN_CLASSES], "burned": t.unit(4, 5, 6, 7),
            "meanDnbr": sum(p[1] for p in parts) / n_valid if n_valid else None,
            "validPixels": n_valid, "classes": classes, "width": plan.width, "height": plan.height, "patches": patches, "notes": notes}


def loss_polygons(r: dict, raster: Raster) -> dict | None:
    geo = ground_geometry(raster.meta, r["width"], r["height"])
    rows = geo.cell_area if geo else np.ones(r["height"])
    labels, n = label_patches(is_loss_class(r["mode"], r["classes"]))
    if not n:
        return {"fc": {"type": "FeatureCollection", "features": []}, "truncated": 0}
    area = patch_areas(labels, n, rows)
    kind = "burned (dNBR ≥ 0.1)" if r["mode"] == "burn" else "forest loss"
    return patches_to_geojson(labels, n, area, raster,
                              lambda i, a: {"patch": i, "kind": kind, **({"area_ha": round(a / 10_000, 4)} if geo else {"pixels": a})})


def _hist_result(parts: list[np.ndarray], what: str) -> dict:
    return {"what": what, "edges": HIST_EDGES.tolist(), "counts": np.sum(parts, axis=0).astype(int).tolist()}


def _joined(parts: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    return np.concatenate([p[0] for p in parts]), np.concatenate([p[1] for p in parts])


#: Patches listed in the result (largest first); the CSV has every patch.
TABLE_PATCHES = 50


def patch_table(r: dict, raster: Raster) -> list[dict]:
    """Every loss (or burned) patch, largest first: area, centre (WGS84, the mean of its cells, which can fall outside a
    curved patch), and its mean ΔNDVI or dNBR, or, for Hansen, the year with most of its loss."""
    geo = ground_geometry(raster.meta, r["width"], r["height"])
    rows = geo.cell_area if geo else np.ones(r["height"])
    labels, n = label_patches(is_loss_class(r["mode"], r["classes"]))
    if not n:
        return []
    area = patch_areas(labels, n, rows)
    h, w = labels.shape
    cells, sr, sc = np.zeros(n + 1), np.zeros(n + 1), np.zeros(n + 1)
    step = max(1, 4_000_000 // max(1, w))
    for r0 in range(0, h, step):
        block = labels[r0 : r0 + step].ravel()
        rr, cc = np.divmod(np.arange(block.size), w)
        cells += np.bincount(block, minlength=n + 1)
        sr += np.bincount(block, weights=rr + r0 + 0.5, minlength=n + 1)
        sc += np.bincount(block, weights=cc + 0.5, minlength=n + 1)
    cells[0] = 1
    a, b, c, d, e, f = tuple(raster.transform)[:6]
    pc, pr = sc / cells, sr / cells  # pixel column and row of each patch centre
    x, y = a * pc + b * pr + c, d * pc + e * pr + f
    if not raster.meta.geographic and raster.crs is not None:
        from pyproj import Transformer

        x, y = Transformer.from_crs(raster.crs, "EPSG:4326", always_xy=True).transform(x, y)
    value_key: str | None = None
    value = np.zeros(n + 1)
    if "_change" in r:
        idx, vals = r["_change"]
        lab = labels.ravel()[idx]
        k = np.bincount(lab, minlength=n + 1)
        k[0] = 1
        value_key, value = ("meanDnbr" if r["mode"] == "burn" else "meanDelta"), np.bincount(lab, weights=vals.astype(np.float64), minlength=n + 1) / k
    elif "_years" in r:
        flat_l, flat_y = labels.ravel(), r["_years"].ravel()
        on = flat_l > 0
        counts = np.bincount(flat_l[on].astype(np.int64) * 256 + flat_y[on], minlength=(n + 1) * 256).reshape(n + 1, 256)
        value_key, value = "mainYear", (2000 + counts.argmax(axis=1)).astype(np.float64)
    out = []
    for i in sorted(range(1, n + 1), key=lambda i: -area[i]):
        row = {"patch": i, "lat": round(float(y[i]), 6), "lon": round(float(x[i]), 6), **({"ha": float(area[i]) / 10_000} if geo else {"pixels": int(area[i])})}
        if value_key:
            row[value_key] = int(value[i]) if value_key == "mainYear" else round(float(value[i]), 4)
        out.append(row)
    return out


def patch_csv(table: list[dict]) -> str:
    keys = list(table[0])
    return "\n".join([",".join(keys), *[",".join(str(row[k]) for k in keys) for row in table]]) + "\n"


def _percent(part: dict, whole: dict) -> str:
    """`part` of `whole` in percent of the land, or of the cells where the area is not known."""
    unit = "pixels" if part["ha"] is None or whole["ha"] is None else "ha"
    return f"{part[unit] / whole[unit] * 100:.2f} %" if whole[unit] else "—"


def format_area(a: dict | None) -> str:
    if not a:
        return "—"
    if a["ha"] is None:
        return f"{a['pixels']:,} px"
    if a["ha"] >= 100:
        return f"{fmt(a['ha'], 5)} ha ({fmt(a['ha'] / 100, 4)} km²)"
    return f"{fmt(a['ha'], 4)} ha"


def _coverage_rows(r: dict) -> list[str]:
    c = r.get("coverage")
    if not c:
        return []
    s = c["share"]
    return [f"| Area compared | {format_area(c['area'])} |", f"| With data on both dates | {s['both'] * 100:.1f} %: {format_area(c['both'])} |",
            f"| With data on the {'pre-fire / post-fire' if r['mode'] == 'burn' else 'earlier / later'} image | {s['before'] * 100:.1f} % / {s['after'] * 100:.1f} % |"]


def forest_markdown(r: dict, names: list[str]) -> str:
    lines = ["## Dataset", "", *[f"- {n}" for n in names], "", "## Results", ""]
    fa = format_area
    if r["mode"] == "ndvi":
        lines += ["| Measure | Value |", "|---|---|", f"| Forest at start ({r['forestRule']}) | {fa(r['forestBefore'])} |",
                  f"| Forest loss (ΔNDVI ≤ {r['lossThreshold']:g}{' in any step' if r.get('lossBySteps') else ''}) | {fa(r['loss'])} |",
                  f"| Loss as share of starting forest | {_percent(r['loss'], r['forestBefore'])} |", f"| Vegetation gain on non-forest | {fa(r['gain'])} |",
                  f"| Mean ΔNDVI (all valid pixels) | {fmt(r['meanDelta'])} |", f"| Valid pixels compared | {r['validPixels']:,} |", *_coverage_rows(r), ""]
        if r.get("lossBySteps"):
            lines += ["### Loss by step (first drop of each cell)", "", "| From | To | Loss first seen | Of it, maybe lost earlier | Starting forest with data on “To” |", "|---|---|---|---|---|",
                      *[f"| {s['from']} | {s['to']} | {fa(s)} | {fa(s['maybeEarlier'])} | {s['forestSeen'] * 100:.1f} % |" for s in r["lossBySteps"]], ""]
    elif r["mode"] == "burn":
        v = r["validPixels"]
        land = {"pixels": v, "ha": None if r["burned"]["ha"] is None else sum(a["ha"] for a in r["classAreas"])}
        lines += ["| Measure | Value |", "|---|---|", f"| Burned area (dNBR ≥ 0.1) | {fa(r['burned'])} |", f"| Mean dNBR (all valid pixels) | {fmt(r['meanDnbr'])} |",
                  f"| Valid pixels compared | {v:,} |", *_coverage_rows(r), "", "### Severity classes", "", "| Class | Area | Share |", "|---|---|---|",
                  *[f"| {c['label']} | {fa(a)} | {_percent(a, land)} |" for c, a in zip(BURN_CLASSES, r["classAreas"], strict=True)], ""]
    else:
        base = r["baseline"]
        lines += ["| Measure | Value |", "|---|---|"]
        if base:
            lines.append(f"| Forest in 2000 (canopy ≥ {r['canopyThreshold']:g} %) | {fa(base)} |")
        lines.append(f"| Total tree-cover loss | {fa(r['totalLoss'])} |")
        if base and base["pixels"]:
            lines.append(f"| Loss as share of 2000 forest | {_percent(r['totalLoss'], base)} |")
        lines += ["", "### Loss by year", "", "| Year | Loss |", "|---|---|", *[f"| {y['year']} | {fa(y['area'])} |" for y in r["byYear"]], ""]
    p = r["patches"]
    if p:
        what = "Burned" if r["mode"] == "burn" else "Loss"
        mmu = f" Minimum mapping unit {p['mmuHa']:g} ha removed {p['removedPatches']:,} patches ({fa(p['removedArea'])})." if p["mmuHa"] > 0 else ""
        lines += [f"{what} patches (8-connected): {p['count']:,}; largest {fa(p['largest'])}.{mmu}", ""]
    lines += ["## Method and limits", "", *[f"- {n}" for n in r["notes"]]]
    return "\n".join(lines)


def legend(mode: str) -> list[ChangeClass]:
    if mode == "burn":
        return list(BURN_CLASSES)
    return [c for c in CHANGE_CLASSES if mode == "ndvi" or c["id"] != 4]
