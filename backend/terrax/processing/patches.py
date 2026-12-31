"""Connected patches (8-connected), minimum mapping unit and patch polygons."""

from __future__ import annotations

import numpy as np
import shapely
from pyproj import Transformer
from rasterio.crs import CRS
from rasterio.features import shapes
from rasterio.warp import transform_geom
from scipy import ndimage
from shapely.geometry import MultiPolygon, mapping, shape
from shapely.geometry.polygon import orient

EIGHT = np.ones((3, 3), dtype=int)


def label_patches(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """8-connected component labels (0 outside, 1..n patch ids in raster-scan order)."""
    labels = np.empty(mask.shape, dtype=np.int32)
    n = ndimage.label(mask, structure=EIGHT, output=labels)
    return labels, int(n)


def patch_areas(labels: np.ndarray, n: int, cell_area_rows: np.ndarray) -> np.ndarray:
    """Area per patch id (index 0 unused), same unit as the row cell areas.

    Counted in blocks of rows so the per-cell weights never exist for the whole grid at once.
    """
    area = np.zeros(n + 1)
    h, w = labels.shape
    step = max(1, 4_000_000 // max(1, w))
    for r0 in range(0, h, step):
        block = labels[r0 : r0 + step]
        area += np.bincount(block.ravel(), weights=np.repeat(cell_area_rows[r0 : r0 + step], w), minlength=n + 1)
    return area


def apply_mmu(classes: np.ndarray, is_target: np.ndarray, replace_with: int, mmu: float, cell_area_rows: np.ndarray) -> dict:
    """Patches of target cells smaller than `mmu` become `replace_with` (in place); returns counts and the area removed."""
    labels, n = label_patches(is_target)
    area = patch_areas(labels, n, cell_area_rows)
    small = area < mmu
    small[0] = False
    classes[small[labels]] = replace_with
    pixels = np.bincount(labels.ravel(), minlength=n + 1)
    kept_ids = np.flatnonzero(~small)[1:] if n else np.array([], dtype=int)
    kept_area = area[kept_ids] if kept_ids.size else np.array([])
    return {
        "removedPatches": int(small.sum()),
        "removedPixels": int(pixels[small].sum()),
        "removedArea": float(area[small].sum()),
        "keptCount": int(kept_ids.size),
        "keptLargest": float(kept_area.max()) if kept_area.size else 0.0,
    }


def _to_lonlat(geoms: list[MultiPolygon], crs) -> list:
    """The geometries in WGS84 longitude and latitude, all in one step: building a transformer takes far longer than
    using it. One that crosses the 180° line or holds a pole goes through GDAL on its own, which cuts it there."""
    tr = Transformer.from_crs(CRS.from_user_input(crs).to_wkt(), "EPSG:4326", always_xy=True)
    moved = shapely.transform(np.array(geoms, dtype=object), lambda xy: np.column_stack(tr.transform(xy[:, 0], xy[:, 1])))
    west, _, east, _ = shapely.bounds(moved).T
    whole = (east - west < 180) & (west > -180) & (east < 180)  # False too where a point has no longitude
    return [m if ok else shape(transform_geom(crs, "EPSG:4326", mapping(g))) for m, ok, g in zip(moved, whole, geoms, strict=True)]


def patches_to_geojson(labels: np.ndarray, n: int, area: np.ndarray, raster, props, max_patches: int = 5000) -> dict | None:
    """One WGS84 MultiPolygon per patch (largest first, at most `max_patches`).

    Rings follow RFC 7946 (outer rings counter-clockwise). Pixels that only touch
    diagonally become separate polygons of the same patch.
    """
    meta = raster.meta
    if not meta.bbox or (not meta.geographic and raster.crs is None):
        return None
    ids = sorted(range(1, n + 1), key=lambda i: -area[i])[:max_patches]
    keep = np.zeros(n + 1, dtype=bool)
    keep[ids] = True
    lab = np.where(keep[labels], labels, 0).astype(np.int32)
    parts: dict[int, list] = {}
    for geom, value in shapes(lab, mask=lab > 0, connectivity=4, transform=raster.transform):
        parts.setdefault(int(value), []).append(shape(geom))
    ids = [i for i in ids if i in parts]
    patches: list = [MultiPolygon(parts[i]) for i in ids]
    if patches and not meta.geographic:
        patches = _to_lonlat(patches, raster.crs)
    features = []
    for i, geom in zip(ids, patches, strict=True):
        geoms = getattr(geom, "geoms", [geom])
        mp = MultiPolygon([orient(p, sign=1.0) for p in geoms])
        coords = [[[[round(x, 7), round(y, 7)] for x, y in ring.coords] for ring in [p.exterior, *p.interiors]] for p in mp.geoms]
        features.append({"type": "Feature", "properties": props(i, float(area[i])), "geometry": {"type": "MultiPolygon", "coordinates": coords}})
    return {"fc": {"type": "FeatureCollection", "features": features}, "truncated": max(0, n - max_patches)}
