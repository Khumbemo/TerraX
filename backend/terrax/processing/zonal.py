"""Zonal statistics: restrict raster analyses to an analysis boundary.

The boundary (WGS84 GeoJSON polygons) is projected into the raster's CRS and
rasterised: a cell is inside when its centre is inside a polygon (holes are
excluded), the same rule GDAL uses for ``all_touched=False``.
"""

from __future__ import annotations

import numpy as np
from affine import Affine
from rasterio.features import geometry_mask
from rasterio.warp import transform_geom
from shapely import make_valid
from shapely.geometry import box, shape

from .rio import Grid, Raster


def boundary_geoms(fc: dict) -> list[dict]:
    geoms = []
    for f in fc.get("features", []):
        g = (f or {}).get("geometry")
        if g and g.get("type") in ("Polygon", "MultiPolygon"):
            geoms.append(g)
    return geoms


def boundary_in_crs(raster: Raster, boundary: dict) -> list[dict]:
    """The boundary's polygons in the raster's CRS; raises when it cannot be used with this raster."""
    meta = raster.meta
    if not meta.bbox:
        raise ValueError("This raster has no georeferencing, so it cannot be clipped to a boundary.")
    geoms = boundary_geoms(boundary["geojson"])
    if not geoms:
        raise ValueError("The boundary has no polygons.")
    if not meta.geographic:
        if raster.crs is None:
            raise ValueError("Clipping to a boundary needs a raster with a declared coordinate reference system.")
        geoms = [transform_geom("EPSG:4326", raster.crs, g) for g in geoms]
    return geoms


def rows_mask(raster: Raster, geoms: list[dict], r0: int, r1: int) -> np.ndarray:
    """Inside-boundary mask for analysis-grid rows r0..r1 (cell centres, as GDAL all_touched=False)."""
    transform = raster.transform @ Affine.translation(0, r0)
    return ~geometry_mask(geoms, out_shape=(r1 - r0, raster.gw), transform=transform, all_touched=False, invert=False)


def boundary_mask(raster: Raster, grid: Grid, boundary: dict) -> tuple[np.ndarray, int]:
    """Boolean mask (True inside) on the analysis grid; raises when there is no overlap."""
    geoms = boundary_in_crs(raster, boundary)
    inside = ~geometry_mask(geoms, out_shape=(grid.height, grid.width), transform=raster.transform, all_touched=False, invert=False)
    n = int(inside.sum())
    if not n:
        raise no_overlap(boundary, raster)
    return inside, n


def apply_mask(grid: Grid, inside: np.ndarray) -> Grid:
    grid.data[~inside] = np.nan
    return grid


def no_overlap(boundary: dict, raster: Raster) -> ValueError:
    """The reason no cell centre is inside the boundary: it lies elsewhere, or on the raster but too small to hold one."""
    bbox = raster.meta.bbox
    if bbox and any(make_valid(shape(g)).intersects(box(*bbox)) for g in boundary_in_crs(raster, boundary)):
        return ValueError(f"No pixel of {raster.meta.filename} has its centre inside the boundary “{boundary['name']}”: it is too small or only touches the edge. "
                          "Clear the boundary to analyse the whole file, or choose one that covers more of it.")
    return ValueError(f"The boundary “{boundary['name']}” does not overlap {raster.meta.filename}. Check that both cover the same area, or clear the boundary to analyse the whole file.")


def too_few(boundary: dict | None, raster: Raster, inside: int, purpose: str) -> ValueError:
    """Not enough pixels to `purpose`: names the boundary when there is one, since it may be left on from another analysis."""
    name = raster.meta.filename
    if not boundary:
        return ValueError(f"{name} has too few valid pixels to {purpose}.")
    pixels = "1 pixel" if inside == 1 else f"{inside:,} pixels"
    return ValueError(f"The analysis boundary “{boundary['name']}” covers {pixels} of {name}: too few valid pixels to {purpose}. "
                      "Clear the boundary to analyse the whole file, or choose one that covers more of it.")


def clip_note(boundary: dict, inside: int, centres: bool = False) -> str:
    cells = "grid cells whose centres fall inside" if centres else "grid cells inside"
    return f"Limited to the analysis boundary “{boundary['name']}” ({boundary['areaM2'] / 10_000:.2f} ha; {inside:,} {cells})."


def clip_to_boundary(raster: Raster, grid: Grid, boundary: dict | None) -> str | None:
    if not boundary:
        return None
    inside, n = boundary_mask(raster, grid, boundary)
    apply_mask(grid, inside)
    return clip_note(boundary, n, centres=True)
