"""Residential plot change and encroachment screening.

1. Images of different dates are put on one grid: for GeoTIFFs, a UTM grid
   around the property boundary (plus a buffer); for plain photos, a common
   pixel grid (the photos must show the same framing).
1b. Co-registration: the shift between the two dates is measured by phase correlation (Kuglin & Hines 1975) of their
   brightness, refined to a fraction of a cell, and the later image is moved back by whole cells (interpolating would blur
   its edges into false change). Its reliability is the peak-to-sidelobe ratio of the correlation surface; an unreliable
   or implausibly large shift is not applied, with a warning. A large real change can pull the peak, so the shift is also
   kept only if it leaves less of the overlap flagged as changed than the images as placed.
2. Relative radiometric normalisation: for each band the later image is
   regressed on the earlier one, and the fit is repeated on pixels with small
   residuals (pseudo-invariant features; Schott, Salvaggio & Volchok 1988).
3. Change magnitude = RMS of the per-band residuals, each divided by its robust
   SD (a normalised change vector, cf. Malila 1980). Each later value is compared with the range the earlier image takes
   within half a cell (what registration leaves), so edges displaced by up to half a cell are not change. Cells are "changed" above
   median + k × 1.4826 × MAD.
4. Changed cells form 8-connected patches (small gaps bridged); patches below a
   minimum area are dropped and the rest are placed relative to the property:
   crossing the line, along the inside edge, elsewhere inside, or outside.
5. The change in excess greenness (ExG) marks vegetation loss or gain, and whether green cover became a roof, paving or bare ground.

A screening aid: it finds where the ground changed, not who is legally entitled
to it.
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import numpy as np
from numba import njit
from pyproj import Transformer
from rasterio.features import geometry_mask
from rasterio.transform import from_bounds
from scipy import ndimage

from ...processing.patches import label_patches, patches_to_geojson
from ...processing.rio import Raster
from ...processing.stats import fmt

ZONES = {
    "crossing": {"label": "Crosses the boundary", "color": [236, 72, 153], "meaning": "A changed patch that is continuous across the boundary line: the pattern expected when a neighbouring structure, fence or field is extended onto the property."},
    "alignment": {"label": "Thin strip along the line", "color": [167, 139, 250], "meaning": "Change hugging the boundary line no deeper than the registration tolerance: usually the images being slightly misaligned (a fence or wall appearing to move), not encroachment."},
    "edge": {"label": "Along the inside edge", "color": [239, 68, 68], "meaning": "Change inside the property within the edge strip, not connected across the line."},
    "inside": {"label": "Elsewhere inside", "color": [250, 204, 21], "meaning": "Change in the interior of the property (often the owner’s own building or clearing)."},
    "outside": {"label": "Outside (neighbours)", "color": [96, 165, 250], "meaning": "Change on neighbouring land, shown for context."},
}
ZONE_CODE = {"crossing": 1, "edge": 2, "inside": 3, "outside": 4, "alignment": 5}
ZONE_ORDER = ["crossing", "edge", "alignment", "inside", "outside"]
DEFAULT_PARAMS = {"sensitivity": 3.0, "minArea": 4.0, "stripWidth": 3.0, "gap": 1.5, "tolerance": 1.0}


def _rgb_bands(r: Raster) -> tuple[list[int], int | None]:
    """The bands to use as red, green and blue, and the transparency band of a drone image, if it has one."""
    n = r.meta.bands
    if n == 4 and r.colors[:3] == ("red", "green", "blue"):
        # Many programs label the fourth band of any 4-band image "alpha"; a real one is only ever clear or opaque.
        (a,) = r.overview([3])
        if np.isin(a[np.isfinite(a)], (0, 255)).all():
            return [0, 1, 2], 3
    return _band_order(n), None


def _band_order(n: int) -> list[int]:
    if n >= 4:
        return [2, 1, 0]  # B2, B3, B4, B8… (Sentinel-2 / Earth Engine order)
    if n == 3:
        return [0, 1, 2]
    return [0, 0, 0]


def _native_cell_m(r: Raster, epsg: int, lon: float, lat: float) -> float | None:
    """The file's pixel size at the property, in metres of the property's UTM grid (any CRS and linear unit)."""
    if not r.meta.pixel_size or not r.meta.bbox:
        return None
    src = "EPSG:4326" if r.meta.geographic else r.crs
    if src is None:
        return None
    px, py = r.meta.pixel_size
    x, y = Transformer.from_crs(4326, src, always_xy=True).transform(lon, lat)
    e, n = Transformer.from_crs(src, epsg, always_xy=True).transform(np.array([x, x + px, x]), np.array([y, y, y - py]))
    size = min(math.hypot(e[1] - e[0], n[1] - n[0]), math.hypot(e[2] - e[0], n[2] - n[0]))
    return size if math.isfinite(size) and size > 0 else None


def _rings(fc: dict) -> list[list]:
    rings = []
    for f in fc.get("features", []):
        g = (f or {}).get("geometry") or {}
        if g.get("type") == "Polygon":
            rings += g["coordinates"]
        elif g.get("type") == "MultiPolygon":
            for p in g["coordinates"]:
                rings += p
    return [r for r in rings if len(r) >= 3]


def prepare_geo_stack(images: list[dict], boundary: dict, buffer_m: float = 20, max_side: int = 1600) -> dict:
    """Resamples georeferenced images onto a UTM grid around the boundary (nearest neighbour)."""
    if len(images) < 2:
        raise ValueError("Add at least two images: an earlier one and a current one.")
    rings = _rings(boundary["geojson"])
    if not rings:
        raise ValueError("The property boundary has no polygon.")
    pts = [p for r in rings for p in r]
    clat = sum(p[1] for p in pts) / len(pts)
    clon = sum(p[0] for p in pts) / len(pts)
    zone = min(60, int((clon + 180) // 6) + 1)
    south = clat < 0
    epsg = (32700 if south else 32600) + zone
    to_en = Transformer.from_crs(4326, epsg, always_xy=True)
    en = [to_en.transform(p[0], p[1]) for p in pts]
    min_e, max_e = min(e for e, _ in en) - buffer_m, max(e for e, _ in en) + buffer_m
    min_n, max_n = min(n for _, n in en) - buffer_m, max(n for _, n in en) + buffer_m
    notes: list[str] = []
    native = [_native_cell_m(i["raster"], epsg, clon, clat) for i in images]
    sizes = [s for s in native if s is not None and s > 0]
    if len(sizes) < len(native):
        raise ValueError("Every image must be georeferenced (with a coordinate reference system) to be placed on the property.")
    # Colour images compare with colour images, and a single band only with the same kind of single band.
    colour = [i["raster"].meta.bands >= 3 for i in images]
    if any(colour) and not all(colour):
        one = next(i for i, c in zip(images, colour, strict=True) if not c)["raster"].meta.filename
        many = next(i for i, c in zip(images, colour, strict=True) if c)["raster"].meta.filename
        raise ValueError(f"{one} has a single band but {many} is a colour image. Compare images of the same kind: all colour (RGB) photos, or all the same index.")
    # Changes need several pixels across the property to be placed against its boundary.
    across = min(max(e for e, _ in en) - min(e for e, _ in en), max(n for _, n in en) - min(n for _, n in en))
    for img, size in zip(images, native, strict=True):
        if size is not None and size * 4 > across:
            raise ValueError(f"{img['raster'].meta.filename} has {fmt(size, 3)} m pixels, too coarse for a property about {fmt(across, 3)} m across "
                             f"(fewer than 4 pixels span it). Use imagery of {fmt(across / 4, 2)} m per pixel or finer.")
    cell = max(0.1, min(sizes))
    span = max(max_e - min_e, max_n - min_n)
    if span / cell > max_side:
        notes.append(f"The finest image is {fmt(cell, 3)} m per pixel; the analysis grid was coarsened to {fmt(span / max_side, 3)} m to stay under {max_side} pixels across.")
        cell = span / max_side
    width, height = math.ceil((max_e - min_e) / cell), math.ceil((max_n - min_n) / cell)
    max_e = min_e + width * cell
    min_n = max_n - height * cell
    if max(sizes) > cell * 1.5:
        notes.append(f"Image resolutions differ ({', '.join(f'{fmt(s, 3)} m' for s in sizes)}); coarser images were resampled (nearest neighbour) onto the {fmt(cell, 3)} m grid, so their edges are blockier and more change can appear along edges.")
    ce = min_e + (np.arange(width) + 0.5) * cell
    cn = max_n - (np.arange(height) + 0.5) * cell
    E, N = np.meshgrid(ce, cn)
    layers = []
    for img in images:
        r: Raster = img["raster"]
        if not r.meta.bbox or (not r.meta.geographic and r.crs is None):
            raise ValueError(f"{r.meta.filename} has no coordinate reference system, so it cannot be placed on the property.")
        idx, alpha = _rgb_bands(r)
        uniq = sorted({*idx, *([] if alpha is None else [alpha])})
        dst = "EPSG:4326" if r.meta.geographic else r.crs
        x, y = Transformer.from_crs(epsg, dst, always_xy=True).transform(E, N)
        # Nearest file pixel of each cell centre, at the file's own resolution.
        bx0, by0, bx1, by1 = r.meta.bbox
        fw, fh = r.meta.width, r.meta.height
        with np.errstate(invalid="ignore"):
            col = np.floor((x - bx0) / ((bx1 - bx0) / fw))
            row = np.floor((by1 - y) / ((by1 - by0) / fh))
            ok = (col >= 0) & (row >= 0) & (col < fw) & (row < fh)
        inside = int(ok.sum())
        if inside < width * height * 0.5:
            raise ValueError(f"{r.meta.filename} covers less than half of the property area. Check that it shows this property.")
        col = np.where(ok, col, 0).astype(np.int64)
        row = np.where(ok, row, 0).astype(np.int64)
        c0, c1 = int(col[ok].min()), int(col[ok].max()) + 1
        r0, r1 = int(row[ok].min()), int(row[ok].max()) + 1
        # Only the window around the property is read, so large orthophotos keep their full resolution.
        data, step = r.read_window(uniq, c0, r0, c1, r1)
        if step > 1:
            notes.append(f"{r.meta.filename}: the area around the property was read at every {step}th pixel to stay within TERRAX_MAX_PIXELS; the analysis grid is coarser than that anyway.")
        cc, rr = (np.clip(col, c0, c1 - 1) - c0) // step, (np.clip(row, r0, r1 - 1) - r0) // step
        bands = dict(zip(uniq, data, strict=True))
        if alpha is not None:  # transparent pixels hold no image, though they are stored as black
            ok &= bands[alpha][rr, cc] > 0
            inside = int(ok.sum())
        rgb = [np.where(ok, bands[b][rr, cc], np.nan).astype(np.float32) for b in idx]
        if inside < width * height:
            notes.append(f"{r.meta.filename} does not cover the whole analysis area; uncovered cells are ignored.")
        size = _native_cell_m(r, epsg, clon, clat) or cell
        layers.append({"label": img["label"], "date": img.get("date"), "rgb": rgb, "blur": _blur_cells(size / cell) if r.lossy else 0})
    transform = from_bounds(min_e, min_n, max_e, max_n, width, height)
    geoms = []
    for f in boundary["geojson"]["features"]:
        g = (f or {}).get("geometry")
        if g and g.get("type") in ("Polygon", "MultiPolygon"):
            from rasterio.warp import transform_geom

            geoms.append(transform_geom("EPSG:4326", f"EPSG:{epsg}", g))
    prop = ~geometry_mask(geoms, out_shape=(height, width), transform=transform, all_touched=False)
    notes.insert(0, f"Images were resampled onto a {width} × {height} grid of {fmt(cell, 3)} m cells in UTM zone {zone}{'S' if south else 'N'} covering the property plus {buffer_m:g} m around it.")
    grid = SimpleNamespace(meta=SimpleNamespace(bbox=(min_e, min_n, max_e, max_n), geographic=False), crs=f"EPSG:{epsg}", transform=transform)
    return {"width": width, "height": height, "cellM": cell, "layers": layers, "property": prop, "grid": grid, "notes": notes, "epsg": epsg}


def _rasterize_rings(rings: list[list[tuple[float, float]]], width: int, height: int) -> np.ndarray:
    """Rings in grid coordinates (col, row), filled by cell centres (even–odd)."""
    from shapely.geometry import Polygon

    geoms = [Polygon(r).__geo_interface__ for r in rings if len(r) >= 3]
    return ~geometry_mask(geoms, out_shape=(height, width), transform=from_bounds(0, height, width, 0, width, height), all_touched=False) if geoms else np.zeros((height, width), bool)


def prepare_photo_stack(photos: list[dict], outline: list[list[float]], ground_width_m: float | None, max_side: int = 1200) -> dict:
    """Plain photos (RGBA arrays) on one pixel grid; they must show the same framing."""
    if len(photos) < 2:
        raise ValueError("Add at least two images: an earlier one and a current one.")
    ref = photos[-1]["rgba"]
    s = min(1.0, max_side / max(ref.shape[1], ref.shape[0]))
    width, height = max(1, round(ref.shape[1] * s)), max(1, round(ref.shape[0] * s))
    notes = []
    aspects = [p["rgba"].shape[1] / p["rgba"].shape[0] for p in photos]
    if max(aspects) / min(aspects) > 1.02:
        notes.append("The photos have different shapes, so they were stretched to the same size; that suggests different framing, which causes false change.")
    layers = []
    for p in photos:
        a = p["rgba"]
        sr = np.minimum(a.shape[0] - 1, np.floor((np.arange(height) + 0.5) / height * a.shape[0]).astype(int))
        sc = np.minimum(a.shape[1] - 1, np.floor((np.arange(width) + 0.5) / width * a.shape[1]).astype(int))
        sub = a[sr][:, sc].astype(np.float32)
        opaque = sub[..., 3] > 127
        layers.append({"label": p["label"], "date": p.get("date"), "rgb": [np.where(opaque, sub[..., b], np.nan) for b in range(3)],
                       "blur": _blur_cells(s * p.get("scale", 1.0)) if p.get("lossy") else 0})
    if len(outline) < 3:
        raise ValueError("Trace the property outline on the current image (at least three corners).")
    prop = _rasterize_rings([[(float(x[0]), float(x[1])) for x in outline]], width, height)
    cell = ground_width_m / width if ground_width_m and ground_width_m > 0 else None
    scale = f" Scale from the entered ground width: {fmt(cell, 3)} m per pixel." if cell else " Without a ground width, sizes are in pixels."
    notes.insert(0, f"Photos were compared pixel by pixel on a {width} × {height} grid; they are not georeferenced, so they must show exactly the same view.{scale}")
    return {"width": width, "height": height, "cellM": cell, "layers": layers, "property": prop, "grid": None, "notes": notes, "epsg": None}


@njit(cache=True)
def _chamfer(source):
    """Two-pass chamfer (3-4) distance in cells to the nearest source cell."""
    h, w = source.shape
    INF = 1e9
    d = np.where(source, 0.0, INF)
    for r in range(h):
        for c in range(w):
            v = d[r, c]
            if c > 0:
                v = min(v, d[r, c - 1] + 3)
            if r > 0:
                v = min(v, d[r - 1, c] + 3)
                if c > 0:
                    v = min(v, d[r - 1, c - 1] + 4)
                if c < w - 1:
                    v = min(v, d[r - 1, c + 1] + 4)
            d[r, c] = v
    for r in range(h - 1, -1, -1):
        for c in range(w - 1, -1, -1):
            v = d[r, c]
            if c < w - 1:
                v = min(v, d[r, c + 1] + 3)
            if r < h - 1:
                v = min(v, d[r + 1, c] + 3)
                if c < w - 1:
                    v = min(v, d[r + 1, c + 1] + 4)
                if c > 0:
                    v = min(v, d[r + 1, c - 1] + 4)
            d[r, c] = v
    return d / 3


def band_fit(a: np.ndarray, b: np.ndarray, valid: np.ndarray) -> tuple[float, float, float]:
    """Gain and offset taking band `a` to band `b` on pseudo-invariant pixels, and the robust SD of the residuals."""
    af, bf = a.ravel().astype(np.float64), b.ravel().astype(np.float64)
    vf = valid.ravel()
    use = vf.copy()
    gain, offset, sigma = 1.0, 0.0, 1.0
    stride = 3 if af.size > 60_000 else 1
    sample_idx = np.arange(0, af.size, stride)
    sample_idx = sample_idx[vf[sample_idx]]
    for _ in range(4):
        n = int(use.sum())
        if n < 10:
            break
        x, y = af[use], bf[use]
        vx = float((x * x).sum() - x.sum() ** 2 / n)
        gain = float((x * y).sum() - x.sum() * y.sum() / n) / vx if vx > 1e-9 else 1.0
        offset = float(y.sum() - gain * x.sum()) / n
        res = bf[sample_idx] - gain * af[sample_idx] - offset
        med = float(np.median(res))
        sigma = max(1e-6, float(np.median(np.abs(res - med))) * 1.4826)
        use = vf & (np.abs(bf - gain * af - offset - med) < 2.5 * sigma)
    rng = float(bf[vf].max() - bf[vf].min()) if vf.any() else 0.0
    sd = max(sigma, rng * 0.01, 1e-6)  # a floor keeps near-noiseless images from flagging tiny differences
    return gain, offset, sd


def _neighbour(a: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """a[y + dy, x + dx], NaN off the edge."""
    h, w = a.shape
    out = np.full((h, w), np.nan)
    out[max(0, -dy) : h - max(0, dy), max(0, -dx) : w - max(0, dx)] = a[max(0, dy) : h + min(0, dy), max(0, dx) : w + min(0, dx)]
    return out


def tolerant_magnitude(A: dict, B: dict, valid: np.ndarray) -> np.ndarray:
    """Change magnitude with a half-cell spatial tolerance, matching what registration leaves (it moves the later image by
    whole cells, so up to half a cell of offset remains). For each band the earlier image, mapped by the pseudo-invariant
    fit, gives an envelope: the lowest and highest value it takes when resampled anywhere within half a cell. Bilinear
    resampling over a quarter-cell square peaks at its corners, so these are the cell, the four edge midpoints and the four
    2 × 2 means. Only the part of the later value outside the envelope counts, divided by the robust SD; the magnitude is
    the RMS over the bands. An edge displaced by up to half a cell drops out; a fence moved by a whole cell, or a new roof,
    stays detected."""
    h, w = valid.shape
    ss = np.zeros((h, w))
    for k in range(3):
        gain, offset, sd = band_fit(A["rgb"][k], B["rgb"][k], valid)
        a = gain * np.asarray(A["rgb"][k], dtype=np.float64) + offset
        n = {(dy, dx): _neighbour(a, dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx}
        cands = [a] + [(a + n[d]) / 2 for d in ((0, -1), (0, 1), (-1, 0), (1, 0))]
        cands += [(a + n[(dy, 0)] + n[(0, dx)] + n[(dy, dx)]) / 4 for dy in (-1, 1) for dx in (-1, 1)]
        lo, hi = a.copy(), a.copy()
        for c in cands[1:]:
            lo, hi = np.fmin(lo, c), np.fmax(hi, c)
        b = np.asarray(B["rgb"][k], dtype=np.float64)
        ss += ((np.maximum(lo - b, 0) + np.maximum(b - hi, 0)) / sd) ** 2
    mag = np.sqrt(ss / 3)
    return np.where(valid & np.isfinite(mag), mag, 0)


GREEN_EXG = 0.05  # working threshold: plants score well above it, grey roofs, paving and soil near 0 (Woebbecke et al. 1995 chromatic ExG)


def _kind(d_exg: float, share_built_over: float, share_greened: float) -> str:
    """Describe a change from the mean change in greenness and the share of its cells that stopped (or started) being green."""
    if d_exg < -0.04:
        return "vegetation → built or bare" if share_built_over >= 0.5 else "vegetation loss"
    if d_exg > 0.04:
        return "built or bare → vegetation" if share_greened >= 0.5 else "vegetation gain"
    return "surface change"


def _exg(layer) -> np.ndarray:
    r, g, b = (x.astype(np.float64) for x in layer["rgb"])
    t = r + g + b
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(t > 0, (2 * g - r - b) / np.where(t > 0, t, 1), 0)


#: Peak-to-sidelobe ratio of the phase correlation above which the measured shift is trusted (pure noise stays well below).
PSR_MIN = 10.0
#: A shift larger than this share of the grid's shorter side is not believed (the images probably show different places).
MAX_SHIFT_SHARE = 0.25


def _brightness(layer: dict) -> np.ndarray:
    g = np.mean(np.stack(layer["rgb"]).astype(np.float64), axis=0)
    ok = np.isfinite(g)
    return np.where(ok, g, np.nanmean(g) if ok.any() else 0.0)


def estimate_shift(a: np.ndarray, b: np.ndarray) -> dict:
    """The displacement (rows, columns) of image `b`'s content relative to `a` (b(x) ≈ a(x − d)), by phase correlation with a
    Hann window and a parabolic sub-cell peak, and its peak-to-sidelobe ratio (PSR: peak height above the surface's mean, in
    standard deviations of the surface outside the peak)."""
    h, w = a.shape
    win = np.outer(np.hanning(h), np.hanning(w))
    fa = np.fft.fft2((a - a.mean()) * win)
    fb = np.fft.fft2((b - b.mean()) * win)
    cross = fb * np.conj(fa)
    surf = np.fft.ifft2(cross / np.maximum(np.abs(cross), 1e-12)).real
    py, px = np.unravel_index(int(np.argmax(surf)), surf.shape)

    def sub(c_m: float, c_0: float, c_p: float) -> float:
        den = c_m - 2 * c_0 + c_p
        return 0.5 * (c_m - c_p) / den if abs(den) > 1e-12 else 0.0

    dy = py + sub(surf[(py - 1) % h, px], surf[py, px], surf[(py + 1) % h, px])
    dx = px + sub(surf[py, (px - 1) % w], surf[py, px], surf[py, (px + 1) % w])
    dy = dy - h if dy > h / 2 else dy
    dx = dx - w if dx > w / 2 else dx
    mask = np.ones_like(surf, bool)
    for yy in range(-5, 6):
        for xx in range(-5, 6):
            mask[(py + yy) % h, (px + xx) % w] = False
    side = surf[mask]
    psr = float((surf[py, px] - side.mean()) / max(side.std(), 1e-12))
    return {"dy": float(dy), "dx": float(dx), "psr": psr}


def register(stack: dict, i_from: int, i_to: int) -> tuple[dict, dict]:
    """The later layer moved onto the earlier one, and what was measured and done."""
    from scipy import ndimage

    A, B = stack["layers"][i_from], stack["layers"][i_to]
    est = estimate_shift(_brightness(A), _brightness(B))
    h, w = stack["property"].shape
    cell = stack.get("cellM")
    shift_cells = math.hypot(est["dy"], est["dx"])
    plausible = shift_cells <= MAX_SHIFT_SHARE * min(h, w)
    confident = est["psr"] >= PSR_MIN and plausible
    info: dict[str, Any] = {"psr": est["psr"], "confident": confident, "applied": False, "cellM": cell,
                            # east and north on a geo grid (rows grow southwards); right and up for photos
                            "east": est["dx"] * (cell or 1.0), "north": -est["dy"] * (cell or 1.0), "shift": shift_cells * (cell or 1.0)}
    if not confident:
        why = "the images share too little unchanged detail" if plausible else "the measured shift is implausibly large (the images may not show the same place)"
        info["warning"] = (f"The two images could not be aligned reliably ({why}), so they were compared as placed. Misalignment between dates is the commonest "
                           f"cause of false change along a boundary: treat changes near the line with caution and check them on the images.")
        return B, info
    # Whole cells only: interpolating a fraction of a cell blurs the later image's edges, and the blur itself reads as change.
    # The rest (at most half a cell each way) stays within the misalignment tolerance.
    sy, sx = round(est["dy"]), round(est["dx"])
    info["residual"] = math.hypot(est["dy"] - sy, est["dx"] - sx) * (cell or 1.0)
    if sy == 0 and sx == 0:
        return B, info
    moved = {**B, "rgb": [ndimage.shift(np.asarray(x, dtype=np.float64), (-sy, -sx), order=0, mode="constant", cval=np.nan).astype(np.float32) for x in B["rgb"]]}
    # Only a candidate: compare_layers keeps it if it leaves less apparent change than the images as placed.
    info["candidate"] = moved
    return B, info


def _shift_text(info: dict) -> str:
    unit, (east, west, north, south) = ("m", ("east", "west", "north", "south")) if info["cellM"] else ("pixels", ("right", "left", "up", "down"))
    ew = f"{fmt(abs(info['east']), 3)} {unit} {east if info['east'] >= 0 else west}"
    ns = f"{fmt(abs(info['north']), 3)} {unit} {north if info['north'] >= 0 else south}"
    return f"{ew} and {ns}"


#: How far, in pixels of the file, JPG compression is taken to spread an edge.
JPG_BLUR_PX = 4


def _blur_cells(cells_per_pixel: float) -> int:
    return max(1, math.ceil(JPG_BLUR_PX * cells_per_pixel - 1e-6))


def _detect(A: dict, B: dict, sensitivity: float) -> tuple[np.ndarray, np.ndarray, float, np.ndarray]:
    """Where both images have data, the change magnitude, its robust threshold and the changed cells."""
    valid = np.all(np.isfinite(np.stack([*A["rgb"], *B["rgb"]])), axis=0)
    mag = tolerant_magnitude(A, B, valid)
    n = valid.size
    take = (np.arange(n) % 3 == 0) | (n < 30_000)
    sample = mag.ravel()[valid.ravel() & take]
    med = float(np.median(sample)) if sample.size else 0.0
    mad = float(np.median(np.abs(sample - med))) * 1.4826 if sample.size else 0.0
    threshold = max(2.5, med + sensitivity * max(mad, 0.25))
    changed = valid & (mag > threshold)
    blur = max(A.get("blur", 0), B.get("blur", 0))
    if blur:
        # JPG spreads the edge of a change into a faint halo. The edge itself lies where the difference is half its peak.
        changed &= mag >= 0.5 * ndimage.maximum_filter(mag, 2 * blur + 1)
    return valid, mag, threshold, changed


def compare_layers(stack: dict, i_from: int, i_to: int, p: dict) -> dict:
    p = {**DEFAULT_PARAMS, **p}
    prop = stack["property"]
    h, w = prop.shape
    A = stack["layers"][i_from]
    B, registration = register(stack, i_from, i_to)
    valid, _, threshold, changed = _detect(A, B, p["sensitivity"])
    moved = registration.pop("candidate", None)
    if moved is not None:
        # A large real change (an extension built against a house of the same colour) can pull the correlation peak to a
        # false offset. Misalignment shows up as spurious change, so the shift is kept only if it leaves a smaller share of
        # the overlap flagged as changed than the images as placed.
        alt = _detect(A, moved, p["sensitivity"])
        share = (int(changed.sum()) / max(int(valid.sum()), 1), int(alt[3].sum()) / max(int(alt[0].sum()), 1))
        registration["changedShare"] = {"asPlaced": share[0], "shifted": share[1]}
        if share[1] < share[0]:
            B, (valid, _, threshold, changed) = moved, alt
            registration["applied"] = True
        else:
            registration["rejected"] = True
    unit = stack["cellM"] ** 2 if stack["cellM"] else 1.0
    len_unit = stack["cellM"] or 1.0
    depth = _chamfer(np.ascontiguousarray(~prop))
    strip = p["stripWidth"] / len_unit
    r = round(p["gap"] / len_unit / 2)
    bridged = ndimage.binary_dilation(changed, structure=np.ones((2 * r + 1, 2 * r + 1), bool)) if r > 0 else changed
    labels, nb = label_patches(bridged)
    lab_c = np.where(changed, labels, 0)
    exg_a, exg_b = _exg(A), _exg(B)
    dexg = exg_b - exg_a
    ids = np.arange(nb + 1)
    cells = np.bincount(lab_c.ravel(), minlength=nb + 1)
    inside = np.bincount(lab_c[prop].ravel(), minlength=nb + 1)
    outside = cells - inside
    max_depth = np.zeros(nb + 1)
    np.maximum.at(max_depth, lab_c[prop & changed], depth[prop & changed])
    touches = np.zeros(nb + 1, bool)
    touches[np.unique(lab_c[prop & changed & (depth <= 1.01)])] = True
    dsum = np.bincount(lab_c.ravel(), weights=dexg.ravel(), minlength=nb + 1)
    green_a, green_b = exg_a >= GREEN_EXG, exg_b >= GREEN_EXG
    built_over = np.bincount(lab_c.ravel(), weights=(green_a & ~green_b).ravel(), minlength=nb + 1)
    greened = np.bincount(lab_c.ravel(), weights=(~green_a & green_b).ravel(), minlength=nb + 1)
    rows, cols = np.indices((h, w))
    sc = np.bincount(lab_c.ravel(), weights=cols.ravel(), minlength=nb + 1)
    sr = np.bincount(lab_c.ravel(), weights=rows.ravel(), minlength=nb + 1)
    raw, nr = label_patches(changed)
    raw_in = prop & (raw > 0)
    rmin = np.full(nr + 1, np.inf)
    rmax = np.zeros(nr + 1)
    rins = np.bincount(raw[raw_in], minlength=nr + 1)
    np.minimum.at(rmin, raw[raw_in], depth[raw_in])
    np.maximum.at(rmax, raw[raw_in], depth[raw_in])
    line_reach = p["gap"] / len_unit + 1
    reach_ok = rmin <= line_reach
    pair = raw_in & reach_ok[raw] & (labels > 0)
    reach_depth = np.zeros(nb + 1)
    reach_inside = np.zeros(nb + 1)
    has_reach = np.zeros(nb + 1, bool)
    if pair.any():
        pairs = np.unique(np.stack([labels[pair], raw[pair]], axis=1), axis=0)
        for bid, rid in pairs:
            has_reach[bid] = True
            reach_depth[bid] = max(reach_depth[bid], rmax[rid])
            reach_inside[bid] += rins[rid]
    patches: list[dict[str, Any]] = []
    zone_of = {}
    for i in ids[1:]:
        if not cells[i] or cells[i] * unit < p["minArea"]:
            continue
        reach = has_reach[i]
        md = max_depth[i]
        if inside[i] and outside[i] and reach:
            zone = "alignment" if reach_depth[i] * len_unit <= p["tolerance"] + 1e-9 else "crossing"
            md = reach_depth[i]
        elif inside[i]:
            zone = "edge" if md <= strip + 1e-9 or touches[i] else "inside"
        else:
            zone = "outside"
        crossing_like = zone in ("crossing", "alignment")
        zone_of[int(i)] = zone
        mean = dsum[i] / cells[i]
        patches.append({
            "id": int(i), "zone": zone, "cells": int(cells[i]), "area": float(cells[i] * unit),
            "areaInside": float((reach_inside[i] if crossing_like else inside[i]) * unit),
            "areaJoinedInside": float((inside[i] - reach_inside[i]) * unit) if crossing_like else 0.0,
            "depthInside": 0.0 if zone == "outside" else float(md * len_unit),
            "kind": _kind(mean, built_over[i] / cells[i], greened[i] / cells[i]),
            "centroid": [float(sc[i] / cells[i]), float(sr[i] / cells[i])],
        })
    classes = np.zeros((h, w), dtype=np.uint8)
    by_zone = {z: 0.0 for z in ZONES}
    code_lut = np.zeros(nb + 1, dtype=np.uint8)
    for i, z in zone_of.items():
        code_lut[i] = ZONE_CODE[z]
    classes = np.where(changed, code_lut[labels], 0).astype(np.uint8)
    for z, c in ZONE_CODE.items():
        by_zone[z] = float((classes == c).sum() * unit)
    changed_inside = float(((classes > 0) & prop).sum() * unit)
    patches.sort(key=lambda x: (ZONE_ORDER.index(x["zone"]), -x["areaInside"]))
    if registration["applied"]:
        left = f"; {fmt(registration['residual'], 2)} {'m' if registration['cellM'] else 'pixels'} remains, less than half a cell" if registration.get("residual") else ""
        registration["text"] = (f"The later image was offset by {_shift_text(registration)} from the earlier one (phase correlation, PSR {registration['psr']:.0f}); "
                                f"it was moved back by whole cells before comparing{left}.")
    elif registration.get("rejected"):
        registration["text"] = (f"Phase correlation suggested an offset of {_shift_text(registration)} (PSR {registration['psr']:.0f}), but moving the later image by it "
                                f"flagged more change, not less, so the images were compared as placed; large changes between the dates can pull the estimate.")
    elif registration["confident"]:
        registration["text"] = f"The two images were already aligned to within half a cell (phase correlation, PSR {registration['psr']:.0f})."
    return {"from": A["label"], "to": B["label"], "registration": registration, "threshold": threshold, "changedInside": changed_inside, "propertyArea": float(prop.sum() * unit),
            "byZone": by_zone, "patches": patches, "classes": classes, "patchLabels": np.where(changed & (code_lut[labels] > 0), labels, 0).astype(np.int32)}


def _date_suffix(layer: dict) -> str:
    d = layer.get("date")
    return f" ({d})" if d and str(d) not in str(layer.get("label") or "") else ""


def area_text(v: float, stack: dict) -> str:
    if not stack["cellM"]:
        return f"{round(v):,} px"
    return f"{fmt(v / 10_000, 4)} ha" if v >= 10_000 else f"{fmt(v, 4)} m²"


def _len_text(v: float, stack: dict) -> str:
    return f"{fmt(v, 3)} m" if stack["cellM"] else f"{fmt(v, 3)} px"


def encroachment_markdown(stack: dict, cmp: dict, timeline: list[dict], p: dict) -> str:
    p = {**DEFAULT_PARAMS, **p}
    at = lambda v: area_text(v, stack)
    crossing = [x for x in cmp["patches"] if x["zone"] == "crossing"]
    edge = [x for x in cmp["patches"] if x["zone"] == "edge"]
    share = f"{cmp['changedInside'] / cmp['propertyArea'] * 100:.1f}" if cmp["propertyArea"] else "—"
    lines = ["## Dataset", "", *[f"- Image {i + 1}: {l['label']}{_date_suffix(l)}" for i, l in enumerate(stack["layers"])],
             f"- Property area on the grid: {at(cmp['propertyArea'])}", "", "## Results", "", f"Comparison: **{cmp['from']} → {cmp['to']}**.", "",
             *([f"> **Alignment warning.** {cmp['registration']['warning']}", ""] if cmp.get("registration", {}).get("warning") else
               [f"Alignment: {cmp['registration']['text']}", ""] if cmp.get("registration", {}).get("text") else []),
             "| Measure | Value |", "|---|---|", f"| Changed area inside the property | {at(cmp['changedInside'])} ({share} %) |",
             f"| Patches crossing the boundary | {len(crossing)} ({at(sum(x['areaInside'] for x in crossing))} of them inside) |",
             f"| Change along the inside edge ({_len_text(p['stripWidth'], stack)} strip) | {at(cmp['byZone']['edge'])} in {len(edge)} patch{'' if len(edge) == 1 else 'es'} |",
             f"| Thin strips along the line (≤ {_len_text(p['tolerance'], stack)}, likely misalignment) | {at(cmp['byZone']['alignment'])} |",
             f"| Change elsewhere inside | {at(cmp['byZone']['inside'])} |", f"| Change outside (context) | {at(cmp['byZone']['outside'])} |", ""]
    if crossing:
        lines += ["### Possible encroachment (patches crossing the boundary)", "",
                  "| Patch | Area inside (touching the line) | Joined change further inside | Total area | Depth into the property | Type |", "|---|---|---|---|---|---|",
                  *[f"| {i + 1} | {at(x['areaInside'])} | {at(x['areaJoinedInside'])} | {at(x['area'])} | {_len_text(x['depthInside'], stack)} | {x['kind']} |" for i, x in enumerate(crossing[:20])], "",
                  "Joined change further inside is change within the gap distance of the crossing patch that does not itself touch the line: for example, the newly built part of an older encroachment, or an unrelated change next to it. Inspect it on the images.", ""]
    else:
        lines += ["No changed patch crosses the boundary line at these settings.", ""]
    if len(timeline) > 1:
        lines += ["### Timeline (each image compared with the current one)", "", "| From | Changed inside | Crossing patches, inside part (touching the line + joined) |", "|---|---|---|"]
        for t in timeline:
            cr = [x for x in t["patches"] if x["zone"] == "crossing"]
            lines.append(f"| {t['from']} | {at(t['changedInside'])} | {at(sum(x['areaInside'] for x in cr))} + {at(sum(x['areaJoinedInside'] for x in cr))} |")
        lines.append("")
    if any(l.get("blur") for l in stack["layers"]):
        stack = {**stack, "notes": [*stack["notes"], f"At least one image is stored as JPG, WebP or HEIC, which blurs edges and would make changes measure too large. Around each change, only cells with at least half the "
                                    f"difference of the strongest cell within {JPG_BLUR_PX} image pixels were counted. A faint change right beside a strong one can therefore measure too small. Strong compression can also leave small, scattered false patches on rough ground such as grass. Uncompressed originals avoid all of this."]}
    lines += ["## Method and limits", "", *[f"- {n}" for n in stack["notes"]],
              f"- Each band of the later image was normalised to the earlier one by a linear fit refitted on unchanged-looking pixels (pseudo-invariant features); change magnitude is the RMS of the robustly standardised residuals. Changed = magnitude above {fmt(cmp['threshold'], 3)} (median + {p['sensitivity']:g} × robust SD, at least 2.5); patches under {at(p['minArea'])} were ignored.",
              f"- Changes closer than {_len_text(p['gap'], stack)} were joined, so an unchanged fence or wall does not split a structure that spans it. Crossing changes that reach no deeper than {_len_text(p['tolerance'], stack)} into the plot are reported separately as likely misalignment.",
              '- "Crosses the boundary" means one changed patch is continuous across the line, as when a neighbouring roof, wall, fence or cultivated field extends onto the plot. It is a pattern in the imagery, not proof of encroachment.',
              "- Misregistration between images (often 1–5 m for free imagery), shadows, parked vehicles, crops, seasons and roof-top views of tall buildings all create change. Check each flagged patch on the images.",
              "- Use the boundary from a registered survey or the official land record; a hand-traced or GPS-walked outline carries its own error of several metres. For legal matters, get a licensed surveyor’s demarcation."]
    return "\n".join(lines)


def layer_rgba(stack: dict, i: int, outline: bool) -> np.ndarray:
    """One 1–99 % stretch shared by the three bands, with the property outline drawn in."""
    bands = stack["layers"][i]["rgb"]
    h, w = bands[0].shape
    step = max(1, (h * w) // 30000)
    vals = np.sort(np.concatenate([b.ravel()[::step] for b in bands]))
    vals = vals[np.isfinite(vals)]
    lo, hi = (vals[int(len(vals) * 0.01)], vals[int(len(vals) * 0.99)]) if vals.size else (0.0, 1.0)
    out = np.zeros((h, w, 4), dtype=np.uint8)
    ok = np.isfinite(bands[0])
    for c in range(3):
        out[..., c] = np.clip(np.round(np.nan_to_num((bands[c] - lo) / ((hi - lo) or 1)) * 255), 0, 255)
    out[..., 3] = np.where(ok, 255, 0)
    if outline:
        prop = stack["property"]
        pad = np.pad(prop, 1, constant_values=False)
        edge = prop & ~(pad[:-2, 1:-1] & pad[2:, 1:-1] & pad[1:-1, :-2] & pad[1:-1, 2:])
        out[edge] = [255, 214, 0, 255]
    return out


def change_rgba(classes: np.ndarray, zones: list[str]) -> np.ndarray:
    out = np.zeros((*classes.shape, 4), dtype=np.uint8)
    for z in zones:
        m = classes == ZONE_CODE[z]
        out[m, :3] = ZONES[z]["color"]
        out[m, 3] = 200
    return out


def change_polygons(stack: dict, cmp: dict) -> dict | None:
    """Crossing and inside-edge change patches as WGS84 polygons (georeferenced stacks only)."""
    if not stack.get("grid"):
        return None
    # The same patches, numbers and areas as the report: crossing patches first, then those along the inside edge.
    chosen = [x for z in ("crossing", "edge") for x in cmp["patches"] if x["zone"] == z]
    if not chosen:
        return {"fc": {"type": "FeatureCollection", "features": []}, "truncated": 0}
    src = cmp["patchLabels"]
    labels = np.zeros_like(src)
    info: dict[int, dict] = {}
    for k, x in enumerate(chosen, 1):
        labels[src == x["id"]] = k
        n_in_zone = sum(1 for y in chosen[:k] if y["zone"] == x["zone"])
        r2 = lambda v: round(v * 100) / 100
        info[k] = {"patch": f"{'Crossing' if x['zone'] == 'crossing' else 'Inside edge'} {n_in_zone}", "zone": ZONES[x["zone"]]["label"], "type": x["kind"],
                   "area_m2": r2(x["area"]), "area_inside_m2": r2(x["areaInside"]), "joined_inside_m2": r2(x["areaJoinedInside"]), "depth_inside_m": r2(x["depthInside"]),
                   "from": cmp["from"], "to": cmp["to"]}
    area = np.array([0.0] + [x["area"] for x in chosen])
    return patches_to_geojson(labels, len(chosen), area, stack["grid"], lambda i, a: info[i])


def stack_bounds(stack: dict) -> list[list[float]] | None:
    if not stack.get("grid"):
        return None
    x0, y0, x1, y1 = stack["grid"].meta.bbox
    tr = Transformer.from_crs(stack["epsg"], 4326, always_xy=True)
    cs = [tr.transform(x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
    return [[min(c[1] for c in cs), min(c[0] for c in cs)], [max(c[1] for c in cs), max(c[0] for c in cs)]]
