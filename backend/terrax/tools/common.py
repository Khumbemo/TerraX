"""Helpers shared by tool runners: parameters, rasters and map overlays."""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Literal, overload

import numpy as np

from ..config import settings
from ..processing.indices import S2_SAID
from ..processing.render import classes_rgba
from ..processing.rio import FILL_VALUES, Raster
from .context import ToolContext, ToolError


def number(params: dict, key: str, default: float, lo: float | None = None, hi: float | None = None, message: str | None = None) -> float:
    v = params.get(key, default)
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ToolError(message or f"“{key}” must be a number.") from None
    if not math.isfinite(v) or (lo is not None and v < lo) or (hi is not None and v > hi):
        raise ToolError(message or f"“{key}” must be between {lo} and {hi}.")
    return v


def mapping(params: dict, key: str) -> dict:
    """A setting made of named values; {} when it is not given."""
    v = params.get(key) or {}
    if not isinstance(v, dict):
        raise ToolError(f"“{key}” must be a mapping of names to values.")
    return v


def file_ids(inputs: dict, key: str, message: str) -> list[str]:
    """An input made of several files, by their ids; [] when it is not given."""
    v = inputs.get(key) or []
    if not isinstance(v, list) or not all(isinstance(i, str) and i for i in v):
        raise ToolError(message)
    return v


def quality(params: dict) -> dict | None:
    """The scene's mask band and its kind (Sentinel-2 SCL or Landsat QA_PIXEL), or None when none is named."""
    qa = mapping(params, "qa")
    if qa.get("kind") not in ("scl", "landsat") or qa.get("band") in (None, ""):
        return None
    try:
        return {"kind": qa["kind"], "band": int(qa["band"])}
    except (TypeError, ValueError):
        raise ToolError("The mask band must be a band number.") from None


def bands(params: dict, key: str) -> dict:
    raw = params.get(key) or {}
    if not isinstance(raw, dict):
        raise ToolError("Band roles must be a mapping such as {\"red\": 2, \"nir\": 3}.")
    out = {}
    for role, i in raw.items():
        if i is None or i == "":
            continue
        try:
            out[str(role)] = int(i)
        except (TypeError, ValueError):
            raise ToolError(f"Band for {role} must be a band number.") from None
    return out


def s2_offsets(params: dict, images: Sequence[Raster], slots: Sequence[str] = ()) -> None:
    """Puts what the person said about the Sentinel-2 numbers (`s2Offset`) on the images: one word for all of them, or a mapping from an
    image, named by its slot (`slots` name the first images), file id or file name, to a word."""
    said = params.get("s2Offset") or "auto"
    each = said if isinstance(said, dict) else {}
    if not all(isinstance(w, str) and w in S2_SAID for w in (each.values() if isinstance(said, dict) else [said])):
        raise ToolError(f"Say how the Sentinel-2 numbers are stored with {', '.join(S2_SAID[:-1])} or {S2_SAID[-1]} (s2Offset), for all images or for each by its file name.")
    known: set[str] = set()
    for i, r in enumerate(images):
        names = [*slots[i : i + 1], r.key, r.meta.filename]
        known.update(names)
        r.s2_offset = next((each[n] for n in names if n in each), "auto") if isinstance(said, dict) else said
    stray = [str(k) for k in each if k not in known]
    if stray:
        raise ToolError(f"The Sentinel-2 setting names {', '.join(stray)}, which is not one of this run's images.")


def _finite(v: Any) -> bool:
    """Whether nested lists hold only numbers. Shapely drops the points that have none, and other readers do not."""
    return all(map(_finite, v)) if isinstance(v, (list, tuple)) else isinstance(v, (int, float)) and math.isfinite(v)


def geojson(value: Any, message: str) -> dict:
    """GeoJSON that came with a request, checked so that its shapes can be read."""
    from shapely.geometry import shape

    try:
        feats = value["features"] if value.get("type") == "FeatureCollection" else [value] if value.get("type") == "Feature" else [{"geometry": value}]
        ok = isinstance(feats, list) and all(isinstance(f.get("properties") or {}, dict) for f in feats)
        for g in (f.get("geometry") for f in feats):
            if g is not None:
                shape(g)
                ok = ok and isinstance(g["type"], str) and all(_finite(p["coordinates"]) for p in (g["geometries"] if g["type"] == "GeometryCollection" else [g]))
    except Exception:  # shapely raises many kinds, by what is wrong
        ok = False
    if not ok:
        raise ToolError(message)
    return value


def boundary(params: dict) -> dict | None:
    b = params.get("boundary")
    if not b:
        return None
    if not isinstance(b, dict) or not isinstance(b.get("geojson"), dict):
        raise ToolError("The analysis boundary is not valid GeoJSON.")
    gj = geojson(b["geojson"], "The analysis boundary is not valid GeoJSON.")
    return {"name": str(b.get("name") or "boundary"), "geojson": gj, "areaM2": number(b, "areaM2", 0, message="The boundary's area must be a number.") if b.get("areaM2") else 0.0}


#: How the screen names each input, for messages about a missing one.
SLOT_NAMES = {
    "a": "the earlier image",
    "b": "the later image",
    "before": "the earlier image",
    "after": "the later image",
    "dem": "an elevation model (DEM GeoTIFF)",
    "dsm": "the surface model (DSM)",
    "dtm": "the terrain model (DTM)",
    "chm": "the canopy height model (CHM)",
    "biomass": "the biomass map",
    "file": "a file",
}


def distinct_dates(ctx: ToolContext, inputs: dict, first: str, second: str) -> None:
    """Two-date comparisons need two different images: the same one twice (even uploaded twice) shows no change."""
    fa, fb = inputs.get(first), inputs.get(second)
    if not fa or not fb:
        return
    same = fa == fb
    if not same:
        pa, pb = ctx.file(str(fa)).path, ctx.file(str(fb)).path
        if pa.stat().st_size == pb.stat().st_size:
            same = _digest(pa) == _digest(pb)
    if same:
        raise ToolError("The earlier and later images are the same file. Choose an image from each date.")


def _digest(path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


@overload
def raster(ctx: ToolContext, inputs: dict, slot: str, required: Literal[True] = ..., *, full: bool = ..., pixels: int | None = ..., heights: bool = ...) -> Raster: ...
@overload
def raster(ctx: ToolContext, inputs: dict, slot: str, required: bool, *, full: bool = ..., pixels: int | None = ..., heights: bool = ...) -> Raster | None: ...
def raster(ctx: ToolContext, inputs: dict, slot: str, required: bool = True, *, full: bool = False, pixels: int | None = None, heights: bool = False) -> Raster | None:
    """An input GeoTIFF; `full` opens it at full resolution (up to TERRAX_MAX_PIXELS) for tools that work in strips, `pixels` with another budget;
    `heights` for elevation models."""
    fid = inputs.get(slot)
    if not fid:
        if required:
            raise ToolError(f"Choose {SLOT_NAMES.get(slot, f'a file for “{slot}”')}.")
        return None
    f = ctx.file(str(fid))
    if f.kind != "raster":
        raise ToolError(f"{f.name} is not a GeoTIFF raster TerraX can read.")
    r = Raster(f.path, f.name, max_pixels=pixels or (settings().max_pixels if full else None), heights=heights)
    r.key = str(fid)
    return r


#: Longest side of map overlay pictures; full-resolution class maps are thinned to this for display only.
DISPLAY_SIDE = 4096


def display_grid(a: np.ndarray, side: int = DISPLAY_SIDE) -> np.ndarray:
    """Every k-th cell of a grid so its longest side is at most `side` (a view; nearest neighbour)."""
    k = max(1, -(-max(a.shape[:2]) // side))
    return a[::k, ::k] if k > 1 else a


#: Grids with a longer side than this also get map tiles; None reads TERRAX_TILES_MIN_SIDE (default 0: every
#: georeferenced grid). The tiles are reprojected to Web Mercator, so the web map places every cell where it is; the
#: single picture can only be stretched over the latitude–longitude bounding box, which for a projected grid (UTM)
#: misplaces cells by tens of metres.
TILES_MIN_SIDE: int | None = None


def grid_crs(r: Raster):
    """The CRS of a raster's analysis grid (WGS84 for geographic files that declare none), or None."""
    if r.crs is not None:
        return r.crs
    return "EPSG:4326" if r.meta.geographic else None


def class_geotiff(ctx: ToolContext, name: str, label: str, classes: np.ndarray, legend: Sequence[Mapping[str, Any]], r: Raster) -> dict | None:
    """A class map as a GeoTIFF on the raster's analysis grid, with its colour table (0 = no data), as a download; None
    when the raster has no georeferencing or the map is on another grid."""
    crs = grid_crs(r)
    if crs is None or classes.shape != (r.gh, r.gw):
        return None
    cmap: dict[int, tuple[int, int, int]] = {0: (0, 0, 0)}
    for c in legend:
        red, green, blue = (int(x) for x in c["color"][:3])
        cmap[int(c["id"])] = (red, green, blue)
    url = ctx.geotiff(name, np.asarray(classes, dtype=np.uint8), r.transform, crs, nodata=0, colormap=cmap,
                      description="; ".join(f"{c['id']} = {c['label']}" for c in legend))
    return ctx.download(f"Export {label} (GeoTIFF)", name, url, "image/tiff") | {"classes": [{"id": int(c["id"]), "label": c["label"]} for c in legend]}


def begin_tiles(ctx: ToolContext, name: str, width: int, height: int, transform, crs, dtype: str, recipe: dict, count: int = 1, nodata: float | None = None):
    """A TileSource for a grid too large for one picture, or None (small grid, or no georeferencing)."""
    from ..processing.maptiles import TileSource

    limit = TILES_MIN_SIDE if TILES_MIN_SIDE is not None else settings().tiles_min_side
    if max(width, height) <= limit or transform is None or crs is None:
        return None
    return TileSource(ctx.dir / f"tiles_{name}.tif", width, height, transform, crs, dtype, recipe, count, nodata)


def finish_tiles(ctx: ToolContext, src, name: str, bounds) -> dict | None:
    """Closes a TileSource and describes its tiles for the map: URL template and the zoom range where they add detail."""
    if src is None:
        return None
    from ..processing.maptiles import cell_size_m, native_zoom

    src.close()
    if not bounds:
        return None
    (s, w), (n, e) = bounds
    lat = (s + n) / 2
    cell_m = (e - w) * 111_320 * math.cos(math.radians(lat)) / src.width
    k = max(1, -(-max(src.width, src.height) // DISPLAY_SIDE))
    cell = cell_size_m(src.transform, src.crs, src.width, src.height)
    return {"url": f"/api/jobs/{ctx.job_id}/tiles/{name}/{{z}}/{{x}}/{{y}}.png", "minzoom": native_zoom(cell_m * k, lat), "maxzoom": native_zoom(cell_m, lat),
            "bounds": [w, s, e, n], **({"cellM": [round(cell[0], 4), round(cell[1], 4)]} if cell else {})}


def class_tiles(ctx: ToolContext, name: str, classes: np.ndarray, legend: Sequence[Mapping[str, Any]], r: Raster) -> dict | None:
    """Full-resolution map tiles of a whole class grid; classes missing from `legend` are transparent."""
    if classes.shape != (r.gh, r.gw):
        return None
    palette = {str(c["id"]): list(c["color"]) for c in legend}
    kind = np.uint16 if classes.dtype == np.uint16 else np.uint8  # a long series has more dates than a byte can count
    src = begin_tiles(ctx, name, classes.shape[1], classes.shape[0], r.transform, grid_crs(r), kind.__name__, {"kind": "classes", "palette": palette}, nodata=0)
    if src is None:
        return None
    step = 4096
    for r0 in range(0, classes.shape[0], step):
        src.write(r0, classes[r0 : r0 + step].astype(kind))
    return finish_tiles(ctx, src, name, r.meta.latlng_bounds)


def class_overlay(ctx: ToolContext, name: str, classes: np.ndarray, legend: Sequence[Mapping[str, Any]], r: Raster, label: str,
                  hide: Collection[int] = ()) -> dict | None:
    """Saves a class map as PNG and returns the map-image description (None without a WGS84 footprint).

    Classes in `hide` stay in the picture (the result panel and the report) but are left clear on the web map's
    tiles, so the basemap shows through them; `mapLegend` lists what the map draws.
    """
    shown = [c for c in legend if c["id"] not in hide]
    tiles = class_tiles(ctx, name.rsplit(".", 1)[0], classes, shown, r)
    classes = display_grid(classes)
    palette = {c["id"]: tuple(c["color"]) for c in legend}
    url = ctx.png(name, classes_rgba(classes, palette, alpha=255))
    bounds = r.meta.latlng_bounds
    return {
        "url": url,
        "bounds": bounds,
        "label": label,
        "legend": [{"color": f"rgb({','.join(str(x) for x in c['color'])})", "label": c["label"]} for c in legend],
        **({"mapLegend": [{"color": f"rgb({','.join(str(x) for x in c['color'])})", "label": c["label"]} for c in shown]} if tiles and hide else {}),
        "width": int(classes.shape[1]),
        "height": int(classes.shape[0]),
        "tiles": tiles,
    } if bounds else {"url": url, "bounds": None, "label": label, "legend": [], "width": int(classes.shape[1]), "height": int(classes.shape[0])}


def clean(obj: Any) -> Any:
    """Drops private keys (leading underscore) and arrays before a result is stored."""
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items() if not str(k).startswith("_") and not isinstance(v, np.ndarray)}
    if isinstance(obj, list):
        return [clean(v) for v in obj]
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def save_npz(path, arrays: dict[str, np.ndarray]) -> None:
    """np.savez with deflate only for integer grids: float grids barely compress, and deflating them costs most of the save time."""
    import zipfile

    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        for key, a in arrays.items():
            info = zipfile.ZipInfo(key + ".npy")
            info.compress_type = zipfile.ZIP_DEFLATED if a.dtype.kind in "iub" else zipfile.ZIP_STORED
            with z.open(info, "w", force_zip64=True) as fh:
                np.lib.format.write_array(fh, np.ascontiguousarray(a), allow_pickle=False)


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


def mark_undeclared_fill(r: Raster) -> None:
    """Treats a standard fill value that a file of heights holds but does not declare as no data, with a warning."""
    fv = undeclared_fill(r)
    if fv is not None:
        r.meta.nodata = fv
        r.meta.warnings.append(f"{r.meta.filename} {FILL_NOTE} {fv:g}, a standard fill value at least {FILL_GAP_M:,.0f} m below every "
                               f"other height; those cells were treated as no data. If {fv:g} is a real height here, set the file's no-data value to something else.")
