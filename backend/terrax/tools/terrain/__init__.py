"""Terrain: slope, aspect, hillshade, relief; hydrology (streams, watersheds) and contours."""

from __future__ import annotations

import math

import numpy as np

from ...config import settings
from ...processing.render import grid_rgba, ramp_rgba, viridis
from ...processing.rio import Ground, Raster, grid_to_lonlat_arrays
from ...processing.stats import fmt
from ...processing.terrain import ASPECTS, CONTOUR_TOLERANCE, SLOPE_CLASSES, analyze_terrain, contours_geojson, flow_routing, nice_interval, slope_rgba, stream_lines, terrain_markdown
from .. import tool
from ..common import DISPLAY_SIDE, begin_tiles, boundary, clean, display_grid, finish_tiles, grid_crs, number, raster, save_npz
from ..context import ToolContext, ToolError

WETNESS_COLORS = ["#f6efd2", "#a6cee3", "#3a87c0", "#0b3b78"]  # dry → wet
ORDER_COLORS = np.array([[125, 211, 252], [56, 189, 248], [14, 165, 233], [2, 132, 199], [3, 105, 161], [30, 64, 175]], dtype=float)


def hillshade_rgba(hs: np.ndarray) -> np.ndarray:
    v = np.nan_to_num(hs)[..., None]
    return grid_rgba(hs, np.concatenate([v * 235 + 10, v * 240 + 12, v * 245 + 18], axis=-1))


def elevation_rgba(z: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return grid_rgba(z, viridis((z - lo) / ((hi - lo) or 1)).astype(float))


def flow_png(ctx_dir, name: str, z: np.ndarray, shade: np.ndarray, acc: np.ndarray, order: np.ndarray, basin: np.ndarray | None = None, outlet: tuple[int, int] | None = None) -> None:
    """Saves the flow map (optionally with a watershed and its outlet) thinned to display size; shade is the hillshade already thinned by display_grid."""
    from ...processing.render import save_png

    k = max(1, -(-max(z.shape) // DISPLAY_SIDE))
    thin = lambda a: a[::k, ::k] if (a is not None and k > 1) else a
    o = (outlet[0] // k, outlet[1] // k) if outlet is not None else None
    save_png(flow_rgba(thin(z), shade, thin(acc), thin(order), thin(basin), o), ctx_dir / name)


def flow_rgba(z: np.ndarray, hs: np.ndarray, acc: np.ndarray, order: np.ndarray, basin: np.ndarray | None = None, outlet: tuple[int, int] | None = None) -> np.ndarray:
    max_log = math.log10(max(float(acc.max()), 1))
    shade = np.where(np.isfinite(hs), hs, 0.5)[..., None]
    t = (np.log10(np.maximum(acc, 1)) / (max_log or 1))[..., None]
    rgb = np.concatenate([shade * 90 + t * 20, shade * 100 + t * 60, shade * 110 + t * 110], axis=-1)
    s = order > 0
    rgb[s] = ORDER_COLORS[np.minimum(len(ORDER_COLORS) - 1, order[s].astype(int) - 1)]
    if basin is not None:
        rgb[basin] = rgb[basin] * 0.5 + np.array([245, 184, 61]) * 0.5
    out = grid_rgba(z, rgb)
    if outlet is not None:
        out[outlet] = [255, 255, 255, 255]
    return out


MAP_STREAM_POINTS = 250_000  # vertices the browser map draws comfortably; exports keep every line


def map_streams(fc: dict) -> tuple[dict, str | None]:
    """The highest whole Strahler orders whose lines fit MAP_STREAM_POINTS vertices, and a note when lower orders are left off the map."""
    feats = fc["features"]
    points: dict[int, int] = {}
    for ft in feats:
        o = ft["properties"]["strahler"]
        points[o] = points.get(o, 0) + len(ft["geometry"]["coordinates"])
    total, lowest = 0, None
    for o in sorted(points, reverse=True):
        if total + points[o] > MAP_STREAM_POINTS:
            break
        total += points[o]
        lowest = o
    if lowest == min(points, default=None):
        return fc, None
    shown = [ft for ft in feats if lowest is not None and ft["properties"]["strahler"] >= lowest]
    tail = "the flow layer shows every channel cell and the streams export holds all lines."
    if not shown:
        note = f"The stream network ({len(feats):,} line{'s' if len(feats) != 1 else ''}) is too large to draw as lines; {tail}"
    else:
        note = f"The map draws streams of Strahler order {lowest} and above ({len(shown):,} of {len(feats):,} lines); {tail}"
    return {"type": "FeatureCollection", "features": shown}, note


def hydrology_markdown(f: dict, valid_km2: float, wetness: dict | None = None) -> str:
    """The report's hydrology section."""
    from ...processing.stats import fmt, thousands

    total_km = sum(f["lengthByOrder"]) / 1000
    density = fmt(total_km / valid_km2, 3) if valid_km2 > 0 else "—"
    lines = [
        "", "## Hydrology", "",
        f"- Channels: cells draining at least {fmt(f['thresholdM2'] / 1e6, 3)} km²; highest Strahler order {f['maxOrder']}; total length {fmt(total_km, 4)} km; drainage density {density} km/km².",
        *[f"- Order {i}: {fmt(l / 1000, 4)} km" for i, l in enumerate(f["lengthByOrder"]) if i > 0],
        f"- Depression filling raised {thousands(f['raisedCells'])} cells by more than 1 mm (largest {fmt(f['maxRaise'], 3)} m).",
        "- Method: Priority-Flood depression filling with an ε gradient (Barnes et al. 2014), D8 steepest-descent flow (O’Callaghan & Mark 1984), Strahler (1957) stream order. "
        "The threshold sets where channels start and is a choice, not a measurement; D8 cannot split flow, so it draws parallel lines on planar slopes.",
    ]
    w = (wetness or {}).get("summary")
    if w:
        lines += [
            f"- Topographic wetness index ln(a / tan β): median {fmt(w['median'], 3)} (quartiles {fmt(w['q1'], 3)}–{fmt(w['q3'], 3)}, range {fmt(w['min'], 3)} to {fmt(w['max'], 3)}).",
            "- Wetness method: D∞ flow (Tarboton 1997) splits each cell's flow between the two cells of its steepest triangular facet, so it follows divergent "
            "and planar slopes that D8 cannot. a is the upslope area per metre of contour across the flow (a plane gives its exact upslope length), tan β the steepest "
            "facet slope, floored at 0.001 on filled flats (Beven & Kirkby 1979; Sørensen et al. 2006). Streams and Strahler orders use D8, as in TauDEM, because D∞ "
            "spreads flow and gives no single channel line; clicked watersheds add the D∞ upslope dependence (the share of each cell's flow reaching the outlet).",
        ]
    return "\n".join(lines)


def watershed_line(area_m2: float, mean_elevation: float | None, mean_slope: float | None) -> str:
    from ...processing.stats import fmt

    return f"- Watershed: {fmt(area_m2 / 1e6, 4)} km² ({fmt(area_m2 / 1e4, 4)} ha), mean elevation {fmt(mean_elevation)} m, mean slope {fmt(mean_slope, 3)}°."


#: Values DEM software writes for "no data". A file that does not declare one can still contain them; read as heights
#: they make cliffs of thousands of metres at every gap and ruin every statistic.
FILL_VALUES = (-9999.0, -99999.0, -32768.0, -32767.0, -3.4028234663852886e38)
#: A fill value is only taken as such when every real height is at least this far above it (m).
FILL_GAP_M = 1000.0


def undeclared_fill(r: Raster) -> float | None:
    """The standard fill value found in a DEM that declares no nodata: present, and far below every other value."""
    if r.meta.nodata is not None:
        return None
    (v,) = r.overview([0])
    v = v[np.isfinite(v)]
    for fv in FILL_VALUES:
        hit = v == np.float32(fv)
        if hit.any() and not hit.all() and float(v[~hit].min()) >= fv + FILL_GAP_M:
            return fv
    return None


FILL_NOTE = "declares no no-data value, but contains"


ZERO_NOTE = "are exactly 0 m, while every other height is"
#: Zeros are pointed out when no other height is lower than this (m); a real coast has every height in between.
ZERO_GAP_M = 10.0


def _zero_note(r: Raster) -> str | None:
    """A warning when 0 stands alone, far below every other height, as when holes were filled with zeros."""
    (v,) = r.overview([0])
    v = v[np.isfinite(v)]
    zero = v == 0
    if not zero.any() or zero.all() or float(v[~zero].min()) < ZERO_GAP_M:
        return None
    share = 100 * float(zero.mean())
    return (f"About {fmt(share, 2)} % of the cells in {r.meta.filename} {ZERO_NOTE} at least {fmt(float(v[~zero].min()), 4)} m. These are probably holes filled with zeros. "
            "They were kept as heights, so slopes, statistics and water flow near them are wrong if they are holes. Set the file's no-data value to 0 and run it again.")


def _fill_notes(r: Raster) -> list[str]:
    return [w for w in r.meta.warnings if FILL_NOTE in w or ZERO_NOTE in w]


def _dem(ctx: ToolContext, inputs: dict) -> Raster:
    """The elevation model; an image with three or more bands is refused (a DEM has one elevation band). A standard
    fill value the file does not declare is treated as no data, with a warning."""
    r = raster(ctx, inputs, "dem", pixels=settings().dem_pixels, heights=True)
    if r.meta.bands >= 3:
        raise ToolError(f"{r.meta.filename} has {r.meta.bands} bands, so it looks like an image rather than an elevation model, which has one band of heights. "
                        "Use a DEM such as SRTM, Copernicus GLO-30 or a LiDAR terrain model.")
    fv = undeclared_fill(r)
    if fv is not None:
        r.meta.nodata = fv
        r.meta.warnings.append(f"{r.meta.filename} {FILL_NOTE} {fv:g}, a standard fill value at least {FILL_GAP_M:,.0f} m below every "
                               f"other height; those cells were treated as no data. If {fv:g} is a real height here, set the file's no-data value to something else.")
    zeros = _zero_note(r)
    if zeros:
        r.meta.warnings.append(zeros)
    return r


def _index_like(e: dict) -> str | None:
    """A warning when every value lies within −1…1, as in an index such as NDVI (a real but very flat DEM is possible)."""
    if e["min"] is not None and e["max"] is not None and e["min"] >= -1 and e["max"] <= 1:
        return ("Every value lies between −1 and 1, as in an index such as NDVI, not elevations in metres. "
                "If this is not a very small, flat area, check that the file is an elevation model.")
    return None


@tool("terrain")
def run(ctx: ToolContext, inputs: dict, params: dict) -> dict:
    r = _dem(ctx, inputs)
    t = analyze_terrain(r, boundary(params))
    t["notes"][:0] = _fill_notes(r)
    ctx.progress(0.6, "Rendering layers")
    e = t["elevation"]
    draw = {
        "hillshade": lambda: hillshade_rgba(display_grid(t["_hillshade"])),
        "slope": lambda: slope_rgba(display_grid(t["_slope"])),
        "elevation": lambda: elevation_rgba(display_grid(t["_dem"]), e["min"], e["max"]),
    }
    layers = dict(zip(draw, ctx.pngs((f"{name}.png", d()) for name, d in draw.items()), strict=True))
    slope = t["_slope"]
    tiles = begin_tiles(ctx, "slope", slope.shape[1], slope.shape[0], r.transform, grid_crs(r), "float32", {"kind": "slope"}, nodata=float("nan")) if slope.shape == (r.gh, r.gw) else None
    if tiles is not None:
        tiles.write(0, slope.astype(np.float32, copy=False))
    tile_info = finish_tiles(ctx, tiles, "slope", r.meta.latlng_bounds)
    crs = grid_crs(r)
    downloads = []
    if crs is not None and slope.shape == (r.gh, r.gw):
        downloads.append(ctx.download("Export slope (GeoTIFF, degrees)", "slope_deg.tif",
                                      ctx.geotiff("slope_deg.tif", slope.astype(np.float32, copy=False), r.transform, crs, nodata=float("nan"), description="slope (degrees)"), "image/tiff"))
        downloads.append(ctx.download("Export hillshade (GeoTIFF)", "hillshade.tif",
                                      ctx.geotiff("hillshade.tif", np.asarray(t["_hillshade"], dtype=np.float32), r.transform, crs, nodata=float("nan"), description="hillshade (0–1)"), "image/tiff"))
    image = {"url": layers["slope"], "bounds": r.meta.latlng_bounds, "label": "Slope classes", "legend": [{"color": c["color"], "label": c["label"]} for c in SLOPE_CLASSES],
             "tiles": tile_info} if r.meta.latlng_bounds else None
    md = terrain_markdown(t, r.meta)
    warn = _index_like(e)
    if warn:
        md = md.replace("## Method and limits", f"## Data quality\n\n- {warn}\n\n## Method and limits", 1)
    return clean({"tool": "terrain", "name": r.meta.filename, "markdown": md, "terrain": t, "layers": layers,
                  "suggestedInterval": nice_interval(t["relief"]), "slopeClasses": SLOPE_CLASSES, "aspects": ASPECTS, "warnings": r.meta.warnings, "map": {"bounds": r.meta.latlng_bounds, "image": image},
                  "downloads": downloads})


@tool("hydrology")
def run_hydrology(ctx: ToolContext, inputs: dict, params: dict) -> dict:
    r = _dem(ctx, inputs)
    km2 = number(params, "thresholdKm2", 0.5, 0.0001, 100000, "Set the stream threshold as a positive area in km².")
    t = analyze_terrain(r, boundary(params))
    geo: Ground = t["_geo"]
    method = params.get("method") or "d8"
    if method not in ("d8", "dinf"):
        raise ToolError("Choose D8 or D∞ for flow accumulation.")
    ctx.progress(0.3, "Filling depressions and routing flow")
    f = flow_routing(t["_dem"], geo, km2 * 1e6, dinf=method == "dinf")
    wetness = None
    twi_tif: np.ndarray | None = None  # the wetness index for its GeoTIFF export
    dinf_grids: dict = {}
    if f["dinf"] is not None:
        from ...processing.stats import summarize_large

        extra = f.pop("dinf")
        twi = extra["twi"]
        dinf_grids = {"facet": extra["facet"], "share": extra["share"]}  # for D∞ watersheds on click
        del extra
        summary = summarize_large(twi[np.isfinite(twi)])
        twi_tif = twi.astype(np.float32) if grid_crs(r) is not None and twi.shape == (r.gh, r.gw) else None
        view = display_grid(twi)
        lo, hi = (float(v) for v in np.nanpercentile(view, [2, 98])) if np.isfinite(view).any() else (0.0, 1.0)
        wetness = {"layer": ctx.png("wetness.png", ramp_rgba(view, lo, hi, WETNESS_COLORS)), "summary": summary.dict() if summary else None,
                   "range": [lo, hi], "colors": WETNESS_COLORS}
        del twi, view
    ctx.progress(0.75, "Tracing streams")
    ll = grid_to_lonlat_arrays(r, f["width"], f["height"])
    downloads = []
    streams = None
    if ll:
        streams = stream_lines(f, ll)
        name = f"{r.meta.filename.rsplit('.', 1)[0]}_streams.geojson"
        downloads.append(ctx.download("Export streams (GeoJSON)", name, ctx.json(name, streams), "application/geo+json"))
    # After the streams, whose button the web app addresses by position.
    crs = grid_crs(r)
    if crs is not None and f["acc"].shape == (r.gh, r.gw):
        acc = np.where(np.isfinite(t["_dem"]), f["acc"], np.nan).astype(np.float32)
        downloads.append(ctx.download("Export flow accumulation (GeoTIFF, upslope area m², D8)", "flow_accumulation_m2.tif",
                                      ctx.geotiff("flow_accumulation_m2.tif", acc, r.transform, crs, nodata=float("nan"), description="upslope area (m²), D8"), "image/tiff"))
        del acc
    if twi_tif is not None:
        downloads.append(ctx.download("Export wetness index (GeoTIFF, TWI, D∞)", "twi.tif",
                                      ctx.geotiff("twi.tif", twi_tif, r.transform, crs, nodata=float("nan"), description="topographic wetness index ln(a / tan β), D∞"), "image/tiff"))
        del twi_tif
    # Kept for watershed clicks; accumulation as float32 is ample for finding the outlet, and the hillshade only feeds the image.
    shade = display_grid(t["_hillshade"])
    save_npz(ctx.dir / "flow.npz", {"dir": f["dir"], "acc": f["acc"].astype(np.float32), "order": f["order"], "dem": t["_dem"], "slope": t["_slope"], "shade": shade, "cell": geo.cell_area,
                                    **dinf_grids})
    flow_png(ctx.dir, "flow.png", t["_dem"], shade, f["acc"], f["order"])
    flow_url = ctx.url("flow.png")
    stats = {k: f[k] for k in ("width", "height", "thresholdM2", "maxOrder", "lengthByOrder", "raisedCells", "maxRaise")}
    valid_km2 = float(np.isfinite(t["_dem"]).sum(axis=1) @ geo.cell_area) / 1e6
    notes = _fill_notes(r)
    if streams is not None:
        streams, note = map_streams(streams)
        notes += [note] if note else []
    out = clean({"tool": "terrain", "name": r.meta.filename, "flow": stats, "layer": flow_url, "downloads": downloads, "notes": notes,
                 "wetness": wetness, "method": method, "markdown": hydrology_markdown(stats, valid_km2, wetness),
                 "demFile": inputs.get("dem"), "boundary": params.get("boundary")})
    out["streams"] = streams  # finite, rounded coordinates already; walking them through clean() is slow on large networks
    return out


@tool("contours")
def run_contours(ctx: ToolContext, inputs: dict, params: dict) -> dict:
    r = _dem(ctx, inputs)
    interval = number(params, "interval", 10, 1e-6, 1e6, "Set a positive contour interval in metres.")
    (dem,) = r.read_bands([0])
    from ...processing.zonal import clip_to_boundary

    clip_to_boundary(r, dem, boundary(params))
    ll = grid_to_lonlat_arrays(r, dem.width, dem.height)
    if not ll:
        raise ToolError("Contours need a DEM with a known coordinate reference system.")
    try:
        out = contours_geojson(dem.data.astype(np.float64), ll, interval)
    except ValueError as e:
        raise ToolError(str(e)) from None
    name = f"{r.meta.filename.rsplit('.', 1)[0]}_contours_{interval:g}m.geojson"
    url = ctx.json(name, out["fc"])
    grid = f"the DEM resampled, each cell = {r.resample_factor:.3g} original pixels; TERRAX_DEM_PIXELS sets the limit" if r.resample_factor > 1 else "full resolution"
    notes = [*_fill_notes(r), f"Contours were traced on a {dem.width}×{dem.height} grid ({grid}) and simplified to within {CONTOUR_TOLERANCE:g} cell of the traced line (Douglas–Peucker)."]
    return clean({"tool": "terrain", "name": r.meta.filename, "contours": {"levels": out["levels"], "lines": len(out["fc"]["features"]), "interval": interval, "points": out["points"]},
                  "geojson": out["fc"], "notes": notes, "downloads": [ctx.download("Export contours (GeoJSON)", name, url, "application/geo+json")]})
