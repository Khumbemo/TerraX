"""One analysed raster layer (a band or a spectral index): statistics, histogram,
preview and report; plus multi-date series with a trend test."""

from __future__ import annotations

import threading
from typing import Any

import numpy as np

from ...processing.dates import date_from_filename, decimal_year
from ...processing.indices import IndexPlan, all_told, index_def, plan_index
from ...processing.render import PREVIEW_MAX_SIDE
from ...processing.report import format_bytes
from ...processing.rio import QA_KINDS, Raster, fill_cells, qa_masked, same_grid
from ...processing.stats import ValueBuffer, fmt, fmt_p, histogram_large, summarize_large, trend_test
from ...processing.tiles import Strip, StripPlan
from ...processing.zonal import clip_note


def _valid_qa(view: dict, r: Raster) -> dict | None:
    """The mask band of a view, or None when none is asked for. A file without that band is refused: its clouds would count as ground."""
    qa = view.get("qa")
    if not qa or qa.get("kind") not in QA_KINDS:
        return None
    if not 0 <= int(qa.get("band", -1)) < r.meta.bands:
        raise ValueError(_no_mask([r], qa))
    return qa


def _no_mask(rasters: list[Raster], qa: dict) -> str:
    have = ", ".join(f"{r.meta.filename} ({r.meta.bands} band{'' if r.meta.bands == 1 else 's'})" for r in rasters)
    return (f"The cloud mask is to be read from band {int(qa.get('band', -1)) + 1}, which {have} {'does' if len(rasters) == 1 else 'do'} not have, so clouds there would count as "
            "ground. Add the mask band, choose another, or run without a mask.")


class _Layer:
    """One band or spectral index of a raster, readable for any rows (QA mask applied)."""

    def __init__(self, r: Raster, view: dict):
        self.r = r
        self.qa = _valid_qa(view, r)
        self.scale = 1.0  # what a single band's values are multiplied by (_index_numbers)
        self.notes: list[str] = []
        self.fill = 0  # cells where every band of the index is 0 (fill), counted as strips are read
        self.fill_values: set[float] = set()
        self._lock = threading.Lock()
        if view.get("mode") == "index":
            self.index: IndexPlan | None = plan_index(r, view["index"], view.get("bands") or {})
            self.notes = list(self.index.notes)
            self.view = {"mode": "index", "index": view["index"], "bands": view.get("bands") or {}, "qa": self.qa} | ({"s2Offset": r.s2_offset} if r.s2_offset != "auto" else {})
        else:
            self.index = None
            band = int(view.get("band", 0))
            self.band = band if 0 <= band < r.meta.bands else 0
            self.view = {"mode": "band", "band": self.band, "qa": self.qa}

    def rows(self, r0: int, r1: int, inside: np.ndarray | None = None) -> tuple[np.ndarray, int]:
        """Values of rows r0..r1 and how many cells (of those `inside` the boundary) the quality mask removed."""
        if self.index:
            a, fill, values = self.index.rows_counted(self.r, r0, r1)
            if fill:
                with self._lock:
                    self.fill += fill
                    self.fill_values.update(values)
        else:
            if self.r.meta.bands > 1:
                # In a multi-band file a cell with every band at the same fill value is fill (the edge of a Sentinel-2 or
                # Landsat export without a declared no-data value). A single band at 0 may be a value (sea level, NDVI 0).
                every = self.r.read_rows(list(range(self.r.meta.bands)), r0, r1)
                a = every[self.band]
                fill_mask, values = fill_cells(every)
                fill = int(fill_mask.sum())
                if fill:
                    a = np.where(fill_mask, np.nan, a)
                    with self._lock:
                        self.fill += fill
                        self.fill_values.update(values)
            else:
                a = self.r.read_rows([self.band], r0, r1)[0]
                if self.scale != 1:
                    a = a * np.float32(self.scale)
        masked = 0
        if self.qa:
            m = qa_masked(self.qa["kind"], self.r.read_rows([self.qa["band"]], r0, r1)[0])
            a[m] = np.nan
            masked = int((m if inside is None else m & inside).sum())
        return a, masked


def _gather(r: Raster, layer: _Layer, boundary=None, with_preview: bool = False, sink=None) -> tuple[np.ndarray, np.ndarray | None, int, int]:
    """Finite values of a layer (float32), its preview grid, cells masked by QA and cells inside the boundary.

    `sink(r0, rows)`, when given, also receives every strip of the layer (NaN outside the boundary and for no data).
    """
    plan = StripPlan(r, boundary)
    w, h = plan.width, plan.height
    pv = pys = pxs = None
    if with_preview:
        sv = min(1.0, PREVIEW_MAX_SIDE / max(h, w))
        ph, pw = max(1, round(h * sv)), max(1, round(w * sv))
        pys = np.minimum(h - 1, (np.arange(ph) / sv).astype(int))
        pxs = np.minimum(w - 1, (np.arange(pw) / sv).astype(int))
        pv = np.full((ph, pw), np.nan, dtype=np.float32)
    collected = ValueBuffer(w * h)

    def work(st: Strip) -> tuple[int, int]:
        a, masked = layer.rows(st.r0, st.r1, st.inside)
        inside = 0
        if st.inside is not None:
            a[~st.inside] = np.nan
            inside = int(st.inside.sum())
        if pv is not None and pys is not None and pxs is not None:
            sel = np.flatnonzero((pys >= st.r0) & (pys < st.r1))
            if sel.size:
                pv[sel] = a[pys[sel] - st.r0][:, pxs]
        if sink is not None:
            sink(st.r0, a.astype(np.float32, copy=False))
        collected.add(a[np.isfinite(a)])
        return masked, inside

    parts = plan.map(work)
    inside = sum(p[1] for p in parts)
    plan.check_overlap(inside)
    return collected.values, pv, sum(p[0] for p in parts), inside


def dataset(r: Raster, view: dict, boundary=None, sink=None) -> tuple[dict, np.ndarray]:
    """Statistics, histogram and hints of one layer, read in strips at full resolution; also returns its preview grid
    (and hands every strip to `sink(r0, rows)` when given)."""
    layer = _Layer(r, view)
    w, h = r.gw, r.gh
    vals, pv, masked, inside = _gather(r, layer, boundary, with_preview=True, sink=sink)
    assert pv is not None
    cells = inside if boundary else w * h
    hints: list[str] = []
    if boundary:
        hints.append(clip_note(boundary, inside))
    if layer.qa:
        frac = masked / cells if cells else 0.0
        layer.notes.append(f"Quality mask from band {layer.qa['band'] + 1} ({QA_KINDS[layer.qa['kind']]['rule']}) removed {frac * 100:.1f} % of pixels.")
    hints += layer.notes
    if layer.fill:
        which = "every band the index uses" if layer.index else "every band"
        hints.append(f"{layer.fill:,} pixels ({layer.fill / (w * h) * 100:.1f} %{' of the whole image' if boundary else ''}) have {which} at exactly {' or '.join(f'{v:g}' for v in sorted(layer.fill_values))}, "
                     + ("the fill value of Sentinel-2 and Landsat products outside the image," if layer.fill_values == {0.0} else "values written where there is no data,")
                     + " and were treated as no data.")
    s = summarize_large(vals)
    view = layer.view
    warnings = list(r.meta.warnings)
    if not s:
        warnings.append("Every pixel is empty or marked as no-data.")
    if s and view["mode"] == "band":
        if s.min >= -1 and s.max <= 1:
            hints.append("Values lie between −1 and 1, consistent with a normalised index such as NDVI.")
        elif r.meta.bands >= 2 and s.min >= 0 and s.max <= 12000:
            hints.append("Values look like surface reflectance scaled by 10,000 (as in Sentinel-2 L2A). Choose a spectral index to derive NDVI, NDWI, NDMI and others.")
    m = r.meta
    ds = {
        "kind": "raster", "filename": m.filename, "sizeBytes": m.size_bytes, "width": m.width, "height": m.height, "bands": m.bands, "view": view,
        "noData": m.nodata, "stats": s.dict() if s else None, "validPixels": int(vals.size), "totalPixels": int(cells),
        "statsResampled": r.resample_factor > 1, "resampleFactor": r.resample_factor, "histogram": histogram_large(vals, s.min, s.max, 30) if s else [], "bbox": m.bbox, "epsg": m.epsg,
        "latLngBounds": m.latlng_bounds, "pixelSize": m.pixel_size, "hints": hints, "warnings": warnings, "bandNames": m.band_names,
    }
    if s and view["mode"] == "index" and view["index"] == "ndvi":
        n = vals.size
        ds["ndviCover"] = {"below02": float((vals < 0.2).sum() / n), "from02to06": float(((vals >= 0.2) & (vals < 0.6)).sum() / n), "from06": float((vals >= 0.6).sum() / n)}
    return ds, pv


def _num_text(v: float) -> str:
    return str(int(v)) if float(v).is_integer() and abs(v) < 1e21 else repr(float(v))


def _crs_text(ds: dict) -> str:
    crs = f"EPSG:{ds['epsg']}" if ds["epsg"] else "unknown"
    px = ds["pixelSize"]
    return crs + (f"; pixel size {fmt(px[0])} × {fmt(px[1])} (CRS units)" if px else "")


def raster_report(ds: dict) -> str:
    s = ds["stats"]
    v = ds["view"]
    layer = f"{index_def(v['index']).name} computed from the assigned bands" if v["mode"] == "index" else f"band {v['band'] + 1} of {ds['bands']}"
    b = ds["latLngBounds"]
    lines = ["## Dataset", "", f"- File: {ds['filename']} (GeoTIFF, {format_bytes(ds['sizeBytes'])})",
             f"- Size: {ds['width']} × {ds['height']} pixels, {ds['bands']} band{'' if ds['bands'] == 1 else 's'}; analysed layer: {layer}",
             f"- CRS: {_crs_text(ds)}",
             f"- Extent (WGS84): {b[0][0]:.4f}° to {b[1][0]:.4f}° N, {b[0][1]:.4f}° to {b[1][1]:.4f}° E" if b else "- Extent: not available in WGS84",
             f"- No-data value: {_num_text(ds['noData']) if ds['noData'] is not None else 'none declared'}; valid pixels {ds['validPixels']:,} of {ds['totalPixels']:,} ({ds['validPixels'] / max(1, ds['totalPixels']) * 100:.1f} %)",
             *([f"- Statistics use a grid reduced {fmt(ds['resampleFactor'] ** 0.5, 3)}× in each direction to stay within the server's pixel limit; pixel counts refer to that grid."] if ds.get("statsResampled") else []),
             "", "## Results", ""]
    if s:
        lines += ["| Statistic | Value |", "|---|---|", f"| Mean ± SD | {fmt(s['mean'])} ± {fmt(s['sd'])} |", f"| Median (IQR) | {fmt(s['median'])} ({fmt(s['q1'])}–{fmt(s['q3'])}) |",
                  f"| Range | {fmt(s['min'])} to {fmt(s['max'])} |", ""]
        cover = ds.get("ndviCover")
        if cover:
            lines += [f"NDVI cover of the valid pixels (indicative USGS ranges): below 0.2 (bare, built or water): {cover['below02'] * 100:.1f} %, "
                      f"0.2–0.6 (sparse to moderate vegetation): {cover['from02to06'] * 100:.1f} %, 0.6 and above (dense vegetation): {cover['from06'] * 100:.1f} %.", ""]
    else:
        lines += ["No valid pixels.", ""]
    lines += [f"- {h}" for h in ds["hints"]]
    return "\n".join(lines)


# ── Multi-date series ────────────────────────────────────────────────────────

MIN_VALID = 0.2


def analyze_stack(rasters: list[Raster], index: str | None, bands: dict, qa: dict | None = None, boundary=None) -> dict:
    if len(rasters) < 2:
        raise ValueError("Add at least two images from different dates.")
    found = [(r, date_from_filename(r.meta.filename)) for r in rasters]
    undated = [r.meta.filename for r, d in found if d is None]
    if undated:
        raise ValueError(f"No date found in: {', '.join(undated)}. Put the acquisition date in each file name (for example S2_2024-03-15_ndvi.tif or LC09_20240315.tif).")
    dated = sorted(((r, d) for r, d in found if d is not None), key=lambda x: x[1])
    notes = []
    if not all(same_grid(rasters[0].meta, r.meta) for r in rasters):
        notes.append("The images are not all on the same grid, so each value covers a slightly different area. Export every date with the same region, scale and CRS for a like-for-like series.")
    label = index_def(index).short if index else "Band 1"
    rows: list[dict[str, Any]] = []
    layers, read_notes, _ = _date_layers([r for r, _ in dated], index, bands, qa)
    for (r, when), layer in zip(dated, layers, strict=True):
        vals, _, _, inside = _gather(r, layer, boundary)
        st = summarize_large(vals)
        cells = inside if boundary else r.gw * r.gh
        frac = vals.size / cells if cells else 0.0
        rows.append({"filename": r.meta.filename, "date": when, "mean": st.mean if st else None,
                     "median": st.median if st else None, "validFraction": frac, "sparse": frac < MIN_VALID,
                     "scaling": layer.index.kind if layer.index else None})
    used = [x for x in rows if not x["sparse"] and x["mean"] is not None]
    trend = trend_test([decimal_year(x["date"]) for x in used], [x["mean"] for x in used])
    if index and any(r.meta.bands == 1 for r in rasters):
        notes.append(f"Single-band files were read as {label} directly.")
    notes += read_notes
    if any(x["sparse"] for x in rows):
        notes.append(f"Images with under {MIN_VALID * 100:g} % valid pixels (the rest clouds or no data) are listed but left out of the trend.")
    if not trend:
        notes.append("At least four usable dates are needed for a trend test.")
    if index:
        notes += scaling_notes([(x["filename"], x["scaling"]) for x in rows])
        said: dict[str, list[str]] = {}  # what was set by hand, each with its images
        for r, layer in zip((r for r, _ in dated), layers, strict=True):
            if layer.index and layer.index.by_hand:
                said.setdefault(layer.index.by_hand, []).append(r.meta.filename)
        notes += [f"{', '.join(files)}: {text}" for text, files in said.items()]
    notes.append("Each date is summarised by the mean over its valid pixels. Mixing seasons, sensors or cloud amounts changes which pixels are averaged, so compare images from the same season (or use a seasonal test on a long series).")
    return {"label": label, "rows": [{**x, "date": x["date"].isoformat()} for x in rows], "trend": trend.dict() if trend else None, "notes": notes}


def _date_layers(rasters: list[Raster], index: str | None, bands: dict, qa: dict | None) -> tuple[list[_Layer], list[str], list[str]]:
    """What each date of a series is read as: the index of its bands, or its single band. Also notes on that for the report, and the single-band
    files whose values cannot be the index (_index_numbers)."""
    notes: list[str] = []
    if qa and qa.get("kind") in QA_KINDS:
        without = [r for r in rasters if 1 < r.meta.bands <= int(qa.get("band", -1))]
        if without:
            raise ValueError(_no_mask(without, qa))
        single = [r.meta.filename for r in rasters if r.meta.bands == 1]
        if single:
            notes.append(f"{', '.join(single)}: a single band, so no cloud mask could be applied. Any cloud left in it counts as ground.")

    def layer(r: Raster) -> _Layer:
        multi = r.meta.bands > 1
        view: dict[str, Any] = {"mode": "index", "index": index, "bands": bands} if index and multi else {"mode": "band", "band": 0}
        return _Layer(r, view | ({"qa": qa} if qa and multi else {}))

    layers = all_told(rasters, layer)
    strange: list[str] = []
    if index:
        name = index_def(index).short
        whole, strange = _index_numbers([x for x in layers if x.r.meta.bands == 1])
        if whole:
            notes.append(f"{', '.join(whole)}: {name} stored as whole numbers × 10,000, so the values were divided by 10,000.")
        if strange:
            notes.append(f"{', '.join(strange)}: {name} lies between −1 and 1, and these values do not, nor do they look like {name} × 10,000. They were used as they are.")
    return layers, notes, strange


def _index_numbers(layers: list[_Layer]) -> tuple[list[str], list[str]]:
    """Finds the single-band index files stored as whole numbers × 10,000 (MODIS and many exports) and sets their scale. Returns the names of
    those files, and of files whose values are an index in neither form. An index lies between −1 and 1, so × 10,000 its values reach hundreds
    or thousands; a date under cloud may not (0.01 is 100), and is then read like the others of its series."""
    kinds: list[str] = []
    for x in layers:
        v = np.abs(x.r.overview([0])[0])
        v = v[np.isfinite(v)]
        top = float(np.percentile(v, 99)) if v.size else 0.0
        if v.size and bool((v == np.round(v)).all()) and v.max() > 1:
            kinds.append("whole" if 255 < top <= 10_000 else "small" if top <= 255 else "strange")
        else:
            kinds.append("index" if top <= 2 else "strange")
    whole, strange = [], []
    for x, kind in zip(layers, kinds, strict=True):
        if kind == "whole" or (kind == "small" and "whole" in kinds):
            x.scale = 1e-4
            whole.append(x.r.meta.filename)
        elif kind != "index":
            strange.append(x.r.meta.filename)
    return whole, strange


def stack_markdown(r: dict) -> str:
    t = r["trend"]
    rows = r["rows"]
    p = lambda v: f"p {fmt_p(v)}" if fmt_p(v).startswith("<") else f"p = {fmt_p(v)}"
    return "\n".join([
        "## Dataset", "", f"- {len(rows)} images, {rows[0]['date']} to {rows[-1]['date']}; value: {r['label']}", "", "## Results", "",
        "| Date | File | Mean | Median | Valid pixels |", "|---|---|---|---|---|",
        *[f"| {x['date']} | {x['filename']} | {fmt(x['mean'])} | {fmt(x['median'])} | {x['validFraction'] * 100:.0f} %{' (excluded)' if x['sparse'] else ''} |" for x in rows], "",
        f"Trend (Mann–Kendall, n = {t['n']}): {t['direction']}, Theil–Sen slope {fmt(t['senSlope'])} per year, {p(t['p'])}." if t else "Trend: not tested (fewer than four usable dates).",
        "", "## Method and limits", "", *[f"- {n}" for n in r["notes"]],
    ])


SCALING_TEXT = {"landsat": "Landsat Collection 2 scale and offset", "s2-offset": "Sentinel-2 with the 2022 offset removed",
                "s2": "Sentinel-2 without the 2022 offset", "reflectance": "reflectance as given"}


def scaling_notes(dates: list[tuple[str, str | None]]) -> list[str]:
    """How each date's band values were turned into reflectance, when dates were handled differently (Sentinel-2 from before
    and after its January 2022 offset)."""
    kinds = {k for _, k in dates if k}
    out = []
    if len(kinds) > 1:
        out.append("Band values were turned into reflectance per date, so dates from different products compare like for like: "
                   + "; ".join(f"{f}: {SCALING_TEXT.get(k or '', k)}" for f, k in dates) + ".")
    return out


#: Indices that rise when trees go: bare ground is brighter in the shortwave infrared and darker in the near-infrared. Of 635 real losses, the map
#: of falls showed 2.8 % with NDBI and 3.9 % with NDWI, against 80 % with NDVI.
RISING_WITH_LOSS = ("ndbi", "ndwi")
FALLS_NOT_LOSS = ("{0} rises where vegetation is lost, and only falls are mapped here, so most losses are missing from this map. "
                  "Use NDVI, NBR or NDMI to map forest loss.")


#: Measured with the standard settings on 312 real losses in Sentinel-2 series with the cloud mask (DISFOR labels, Viehweger et al.), none of them used to choose the settings.
NDVI_MISSES = ("NDVI misses many forest losses in series from every season: of 312 real losses labelled by people in Sentinel-2 images, this model with its standard settings "
               "missed 45 % in NDVI and 27 % in NBR. For forest, use NBR where the images have a shortwave infrared band.")
#: Clear observations in a row that confirm a disturbance in the seasonal model, unless the user sets another number (seasonal.py says why 5).
CONFIRM = 5


def analyze_breaks(rasters: list[Raster], index: str | None, bands: dict, qa: dict | None = None, boundary=None, min_drop: float = 0.15,
                   model: str = "single", consecutive: int = CONFIRM) -> dict:
    """Per-pixel disturbance dating over a dated series on one grid, read in strips: one drop on a trend
    (processing.breaks, `model` "single") or a seasonal model with several breaks and recovery (processing.seasonal)."""
    from ...processing.tiles import class_totals
    from .breaks import MIN_DATES, fit_breaks
    from .seasonal import INIT, MAX_BREAKS, fit_seasonal

    if model not in ("single", "seasonal"):
        raise ValueError("The disturbance model is single (one drop, images from one season) or seasonal (several, any month).")
    seasonal = model == "seasonal"
    if seasonal and not 2 <= consecutive <= 6:
        raise ValueError("Set the observations that confirm a disturbance between 2 and 6.")

    found = [(r, date_from_filename(r.meta.filename)) for r in rasters]
    undated = [r.meta.filename for r, d in found if d is None]
    if undated:
        raise ValueError(f"No date found in: {', '.join(undated)}. Put the acquisition date in each file name (for example S2_2024-03-15_ndvi.tif).")
    dated = sorted(((r, d) for r, d in found if d is not None), key=lambda x: x[1])
    if seasonal and (len(dated) < INIT + consecutive or (dated[-1][1] - dated[0][1]).days < 365):
        raise ValueError(f"The seasonal model needs at least {INIT + consecutive} dates over more than a year (a stable year to learn the season, then "
                         f"{consecutive} dates to confirm a drop); add more images, from any month" + (", or set “Confirm after” to a smaller number." if consecutive > 2 else "."))
    if len(dated) < MIN_DATES:
        raise ValueError(f"Mapping disturbances needs at least {MIN_DATES} dates (two before a drop, two after, and one to fit the trend); add more images.")
    if len({d for _, d in dated}) < len(dated):
        raise ValueError("Two images have the same date. Keep one image per date.")
    ref = dated[0][0]
    if not all(same_grid(ref.meta, r.meta) for r, _ in dated):
        raise ValueError("Mapping disturbances compares each pixel across dates, so every image must be on the same grid. Export each date with the same region, scale and CRS.")
    if not 0 < min_drop <= 2:
        raise ValueError("Set the smallest drop to map between 0 and 2 (for NDVI, 0.15 is a common choice).")
    layers, read_notes, strange = _date_layers([r for r, _ in dated], index, bands, qa)
    if strange and index:
        name = index_def(index).short
        raise ValueError(f"{', '.join(strange)}: the values are not {name}, which lies between −1 and 1 (or is stored as whole numbers × 10,000), so a smallest drop of "
                         f"{fmt(min_drop)} means nothing there. Export {name} itself.")
    t = np.array([decimal_year(d) for _, d in dated])
    n = len(dated)
    plan = StripPlan(ref, boundary)
    w, h = plan.width, plan.height
    kind = np.uint8 if n <= 255 else np.uint16  # a class is a date's number in the series
    classes = np.zeros((h, w), dtype=kind)
    magnitude = np.full((h, w), np.nan, dtype=np.float32)
    if seasonal:
        latest = np.zeros((h, w), dtype=kind)
        count = np.full((h, w), 255, dtype=np.uint8)
        recovery = np.full((h, w), np.nan, dtype=np.float32)
        every = np.zeros(n, dtype=np.int64)  # disturbances (all, not only first) per date, in cells
        every_area = np.zeros(n)

    def work(st: Strip) -> tuple[int, int, int, np.ndarray | None]:
        y = np.stack([layer.rows(st.r0, st.r1)[0] for layer in layers]).reshape(n, -1)
        if st.inside is not None:
            y[:, ~st.inside.ravel()] = np.nan
        if seasonal:
            r = fit_seasonal(t, y, min_drop, consecutive=consecutive)
            ok, nb, idx = r["valid"], r["count"], r["index"]
            shape = (st.r1 - st.r0, w)
            classes[st.rows] = np.where(ok, np.where(nb > 0, idx[:, 0], 1), 0).reshape(shape).astype(kind)
            last = idx[np.arange(idx.shape[0]), np.clip(np.minimum(nb, MAX_BREAKS) - 1, 0, None)]
            latest[st.rows] = np.where(ok, np.where(nb > 0, last, 1), 0).reshape(shape).astype(kind)
            count[st.rows] = np.where(ok, np.minimum(nb, 254), 255).reshape(shape).astype(np.uint8)  # 255: never analysed (the GeoTIFF's no data)
            magnitude[st.rows] = r["magnitude"][:, 0].reshape(shape).astype(np.float32)
            recovery[st.rows] = r["recovery"].reshape(shape).astype(np.float32)
            rows_area = np.repeat(plan.geo.cell_area[st.r0 : st.r1], w) if plan.geo else None
            for b in range(MAX_BREAKS):
                hit = idx[:, b] >= 0
                if hit.any():
                    np.add.at(every, idx[hit, b], 1)
                    if rows_area is not None:
                        np.add.at(every_area, idx[hit, b], rows_area[hit])
            need = r["needed"][ok]
            # Pixels by the drop they needed, in thousandths: enough for its median.
            by_need = np.bincount(np.minimum(np.rint(need * 1000), 4000).astype(np.int64), minlength=4001)
            return int(ok.sum()), int(st.inside.sum()) if st.inside is not None else 0, int((need > min_drop).sum()), by_need
        after, _, c, nv = fit_breaks(t, y, min_drop)
        cls = np.where(nv >= MIN_DATES, np.where(after >= 0, after, 1), 0).astype(kind)  # 0 too few dates, 1 no disturbance, k drop first seen at date k
        classes[st.rows] = cls.reshape(st.r1 - st.r0, w)
        magnitude[st.rows] = c.reshape(st.r1 - st.r0, w).astype(np.float32)
        return int((nv >= MIN_DATES).sum()), int(st.inside.sum()) if st.inside is not None else 0, 0, None

    parts = plan.map(work)
    inside = sum(p[1] for p in parts)
    plan.check_overlap(inside)
    counts, areas = class_totals(classes, plan.geo.cell_area if plan.geo else None, n, plan.row_blocks())
    label = index_def(index).short if index else "Band 1"
    dates = [d.isoformat() for _, d in dated]
    first_k = range(INIT, n) if seasonal else range(2, n - 1)  # where a first disturbance can be dated
    by_date = [{"date": dates[k], "previous": dates[k - 1], "pixels": int(counts[k]), "ha": float(areas[k]) / 1e4 if areas is not None else None}
               for k in first_k if counts[k]]
    analysed = int(sum(p[0] for p in parts))
    too_few = (inside if boundary else h * w) - analysed
    caution = FALLS_NOT_LOSS.format(label) if index in RISING_WITH_LOSS else None
    disturbed = int(sum(counts[k] for k in first_k))
    disturbed_ha = float(sum(areas[k] for k in first_k)) / 1e4 if areas is not None else None
    scale_notes = scaling_notes([(r.meta.filename, layer.index.kind if layer.index else None) for (r, _), layer in zip(dated, layers, strict=True)])
    if seasonal:
        res = _seasonal_result(label, dates, min_drop, consecutive, w, h, analysed, too_few, disturbed, disturbed_ha, by_date, plan, classes, magnitude,
                               latest, count, recovery, every, every_area)
        needed = np.cumsum(np.sum([p[3] for p in parts], axis=0))
        res |= {"neededMorePixels": sum(p[2] for p in parts), "neededMedian": float(np.searchsorted(needed, analysed / 2)) / 1000 if analysed else None}
        if index == "ndvi":
            res["notes"].append(NDVI_MISSES)
        res["notes"] += scale_notes + read_notes
        return res | {"caution": caution}
    notes = [
        f"Each pixel's {label} series was tested for one abrupt drop on a linear trend (y = a + b·t + c·[t ≥ t_k], the single-break model of BFAST, Verbesselt et al. 2010) "
        f"against a trend alone, by the Bayesian information criterion with the break date counted as a parameter. Disturbed: the break model wins, the drop is at least {fmt(min_drop)} and the values really fell: "
        f"the first two clear values after the drop lie below every clear value before it (the first by {fmt(min_drop / 3, 2)}), or both at least {fmt(min_drop)} below the last two before it.",
        "Where the values differ much between years although nothing changed (grassland, cropland), some false drops remain: in simulated series of 6 to 12 years with a standard "
        "deviation of 0.10 between years, 8 to 10 % of places were mapped with a smallest drop of 0.15. In steadier forest (0.02) there were none.",
        "A disturbance is dated by the clear observations around it: it happened after the pixel's last clear date before the drop and by its first clear date after. "
        "The map shows that first date; where a cloudy date sits next to the drop, the interval is wider than one step of the series.",
        f"Pixels need at least {MIN_DATES} clear dates, with two on each side of a drop; {too_few:,} pixels had fewer and are left empty.",
        "One break per pixel: a second disturbance, or a recovery after the drop, is not modelled. Use images from the same season so that phenology does not read as change.",
    ]
    if plan.geo:
        notes.append(plan.geo.note)
    notes += scale_notes + read_notes
    return {"model": "single", "label": label, "caution": caution, "dates": dates, "minDrop": min_drop, "width": w, "height": h, "analysedPixels": analysed, "disturbedPixels": disturbed,
            "disturbedHa": disturbed_ha, "byDate": by_date, "notes": notes,
            "classes": classes, "magnitude": magnitude, "_rowArea": plan.geo.cell_area if plan.geo else None}


def _seasonal_result(label, dates, min_drop, consecutive, w, h, analysed, too_few, disturbed, disturbed_ha, by_date, plan, classes, magnitude, latest, count,
                     recovery, every, every_area) -> dict:
    from .seasonal import INIT

    area = plan.geo.cell_area[:, None] if plan.geo else None

    def ha(mask: np.ndarray) -> float | None:
        return float((mask * area).sum()) / 1e4 if area is not None else None

    rec = recovery[np.isfinite(recovery)]
    repeated = (count >= 2) & (count != 255)
    all_dates = [{"date": dates[k], "previous": dates[k - 1], "pixels": int(every[k]), "ha": float(every_area[k]) / 1e4 if area is not None else None}
                 for k in range(len(dates)) if every[k]]
    notes = [
        f"Each pixel's {label} series was followed with a season-trend model (y = a + b·t + c·cos 2πt + d·sin 2πt), in the manner of CCDC (Zhu & Woodcock 2014): "
        f"fitted on its first stable year of clear observations (at least {INIT}), then each later observation compared with the model's prediction. "
        f"{consecutive} observations in a row that drop by at least max(3σ, {fmt(min_drop)}) below it confirm a disturbance, dated by the first of them (σ is the usual size of the model's errors, from "
        "their median, so that a few dates spoilt by snow, shadow or haze do not hide a loss); "
        "a single low value followed by a normal one is treated as noise and left out. After a disturbance a new model starts, so a pixel can have several.",
        "The annual cycle is part of the model, so images from any month can be used: a dry-season low is expected, not a disturbance. Only drops are mapped.",
        "A disturbance is dated by the clear observations around it: after the last clear date before the drop and by the first one in it (the map shows that date).",
        "A disturbance in a pixel's first year of clear data cannot be detected (there is no stable year before it to compare with), nor one in its last "
        f"{consecutive - 1} clear dates (too few to confirm it).",
        "Recovery is the share of the last drop regained by the end of the series: the level at the end, without the season and from the last half-year and the trend of the last two years, compared "
        "with the level of the model before the drop (1 = back to that level). It is empty where the series after the drop is shorter than a year.",
        f"{too_few:,} pixels never had a stable year of clear observations and are left empty.",
        "TerraX's simplifications of CCDC: one harmonic, one index with a one-sided threshold, and outliers handled only by the median error and the consecutive-observation rule.",
    ]
    if plan.geo:
        notes.append(plan.geo.note)
    return {"model": "seasonal", "label": label, "dates": dates, "minDrop": min_drop, "consecutive": consecutive, "width": w, "height": h,
            "analysedPixels": analysed, "disturbedPixels": disturbed, "disturbedHa": disturbed_ha, "byDate": by_date, "allByDate": all_dates,
            "repeatedPixels": int(repeated.sum()), "repeatedHa": ha(repeated), "recoveryMedian": float(np.median(rec)) if rec.size else None,
            "recoveryPixels": int(rec.size), "notes": notes, "classes": classes, "magnitude": magnitude, "latest": latest, "count": count,
            "recovery": recovery, "_rowArea": plan.geo.cell_area if plan.geo else None}


def _needed_more(r: dict) -> list[str]:
    """A warning that the smallest drop set was not enough in part of the area (seasonal model)."""
    more, pixels = r.get("neededMorePixels", 0), r["analysedPixels"]
    if not pixels or more / pixels < 0.005:
        return []
    return [f"**Smaller losses can be missing:** in {more / pixels * 100:.0f} % of the pixels the values vary so much between dates that a drop had to be larger than the "
            f"{fmt(r['minDrop'])} you set to be mapped (needed by half of all pixels: {fmt(r['neededMedian'], 2)} or more).", ""]


def breaks_markdown(r: dict) -> str:
    unit = "ha" if r["disturbedHa"] is not None else "pixels"
    total = fmt(r["disturbedHa"], 4) + " ha" if r["disturbedHa"] is not None else f"{r['disturbedPixels']:,} pixels"
    return "\n".join([
        "## Dataset", "", f"- {len(r['dates'])} dates, {r['dates'][0]} to {r['dates'][-1]}; value: {r['label']}; {r['analysedPixels']:,} pixels with enough clear dates", "",
        "## Results", "", *([f"**Note:** {r['caution']}", ""] if r["caution"] else []), f"Disturbed (drop of at least {fmt(r['minDrop'])}): {total}.", "", *_needed_more(r),
        f"| Drop first seen | Previous date | Area ({unit}) |", "|---|---|---|",
        *[f"| {x['date']} | {x['previous']} | {fmt(x['ha'], 4) if x['ha'] is not None else x['pixels']} |" for x in r["byDate"]],
        *(_seasonal_markdown(r, unit) if r.get("model") == "seasonal" else []),
        "", "## Method and limits", "", *[f"- {n}" for n in r["notes"]],
    ])


def _seasonal_markdown(r: dict, unit: str) -> list[str]:
    def area(ha: float | None, px: int) -> str:
        return f"{fmt(ha, 4)} ha" if ha is not None else f"{px:,} pixels"

    rec = "—" if r["recoveryMedian"] is None else f"{r['recoveryMedian'] * 100:.0f} % of the drop regained (median of {r['recoveryPixels']:,} pixels)"
    return ["", "The table above dates each pixel's first disturbance.", "",
            f"- Disturbed more than once: {area(r['repeatedHa'], r['repeatedPixels'])}.", f"- Recovery after the last disturbance: {rec}.", "",
            "All disturbances, by date (a pixel disturbed twice counts at both dates):", "",
            f"| Drop first seen | Previous date | Area ({unit}) |", "|---|---|---|",
            *[f"| {x['date']} | {x['previous']} | {fmt(x['ha'], 4) if x['ha'] is not None else x['pixels']} |" for x in r["allByDate"]]]
