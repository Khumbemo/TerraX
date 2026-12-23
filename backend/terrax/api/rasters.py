"""Quick interactive raster requests: composites, the pixel inspector and watersheds."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel

from .. import auth, isolate, ratelimit, storage
from ..auth import Principal, principal
from ..config import settings
from ..processing.photos import preview_jpg
from ..processing.render import PREVIEW_MAX_SIDE, composite_rgba, png_bytes
from ..processing.rio import Raster, qa_masked
from ..signing import sign_urls
from .apart import apart

router = APIRouter()
media = APIRouter()


#: Longest time for a preview or a pixel, seconds.
PREVIEW_S = 120
#: A photo preview is as large as Residential plot works with, since outlines are traced on it.
PHOTO_SIDE = 1600


def _preview(fn: Callable[..., Any], *args: Any) -> Any:
    """Reads a stored image in its own process, so a damaged one fails its preview and not the server."""
    try:
        return isolate.maybe(fn, *args, timeout_s=PREVIEW_S)
    except isolate.Stopped as err:
        why = {"memory": "the server ran out of memory", "time": "it took too long"}.get(err.reason, "the image may be damaged")
        raise HTTPException(422, f"This image could not be read: {why}.") from None


def _raster(file_id: str, max_pixels: int | None = None, heights: bool = False) -> Raster:
    f = storage.get_file(file_id)
    if f.kind != "raster":
        raise HTTPException(400, f"{f.name} is not a raster.")
    return Raster(f.path, f.name, max_pixels=max_pixels, heights=heights)


@media.get("/api/rasters/{file_id}/composite.png")
def composite(file_id: str, request: Request, bands: str = Query(..., description="three 0-based band indices, e.g. 2,1,0"), lo: float = 2, hi: float = 98,
              qaBand: int | None = None, qaKind: str | None = None, t: str | None = Query(None, max_length=80)) -> Response:
    from ..signing import check

    if not (t and check("file", file_id, t)):
        auth.own_file(principal(request), file_id)
    png = _preview(_composite, file_id, bands, lo, hi, qaBand, qaKind)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


def _composite(file_id: str, bands: str, lo: float, hi: float, qa_band: int | None, qa_kind: str | None) -> bytes:
    r = _raster(file_id)
    try:
        idx = [int(b) for b in bands.split(",")]
    except ValueError:
        raise HTTPException(400, "bands must be three numbers such as 2,1,0") from None
    if len(idx) != 3 or any(i < 0 or i >= r.meta.bands for i in idx):
        raise HTTPException(400, f"Choose three bands between 1 and {r.meta.bands}.")
    if not 0 <= lo < hi <= 100:
        raise HTTPException(400, "Set the stretch as two percentiles between 0 and 100, low below high (for example 2 and 98).")
    # A preview needs only a decimated read, not the whole bands.
    grids = r.overview(idx, max_side=PREVIEW_MAX_SIDE)
    if qa_band is not None and qa_kind in ("scl", "landsat") and 0 <= qa_band < r.meta.bands:
        bad = qa_masked(qa_kind, r.overview([qa_band], max_side=PREVIEW_MAX_SIDE)[0])
        for g in grids:
            g[bad] = np.nan
    rgba, _ = composite_rgba(grids, (lo / 100, hi / 100))
    return png_bytes(rgba)


@media.get("/api/files/{file_id}/preview.jpg")
def photo_preview(file_id: str, request: Request, t: str | None = Query(None, max_length=80)) -> Response:
    """An uploaded photo as an upright JPG, for browsers that cannot show the file itself (iPhone HEIC)."""
    from ..signing import check

    if not (t and check("file", file_id, t)):
        auth.own_file(principal(request), file_id)
    f = storage.get_file(file_id)
    if f.kind != "image":
        raise HTTPException(400, f"{f.name} is not a photo.")
    return Response(_preview(preview_jpg, f.path, PHOTO_SIDE), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/api/rasters/{file_id}/pixel")
def pixel(file_id: str, col: float, row: float, width: int, height: int, request: Request, qaBand: int | None = None, qaKind: str | None = None,
          p: Principal = Depends(principal)) -> dict:
    """Values of every band at a point given in preview-grid coordinates (width × height), read from the full-resolution file."""
    ratelimit.check("interactive", p.owner, auth.client_ip(request))
    auth.own_file(p, file_id)
    return _preview(_pixel, file_id, col, row, width, height, qaBand, qaKind)


def _pixel(file_id: str, col: float, row: float, width: int, height: int, qa_band: int | None, qa_kind: str | None) -> dict:
    r = _raster(file_id)
    W, H = r.meta.width, r.meta.height
    gc = int(min(W - 1, max(0, col / width * W)))
    gr = int(min(H - 1, max(0, row / height * H)))
    values = r.pixel(gc, gr)
    lat = lon = None
    if r.meta.bbox:
        from ..processing.rio import grid_to_lonlat

        ll = grid_to_lonlat(r, W, H)
        if ll:
            lon, lat = ll(gc + 0.5, gr + 0.5)
    masked = None
    if qa_band is not None and qa_kind in ("scl", "landsat") and 0 <= qa_band < r.meta.bands:
        q = values[qa_band]
        masked = bool(qa_masked(qa_kind, np.array([np.nan if q is None else q]))[0])
    return {"col": gc, "row": gr, "values": values, "bandNames": r.meta.band_names, "lat": lat, "lon": lon, "masked": masked}


class OutletRequest(BaseModel):
    col: float
    row: float


@router.post("/api/terrain/{job_id}/watershed")
def watershed(job_id: str, req: OutletRequest, request: Request, p: Principal = Depends(principal)) -> dict:
    """Watershed draining to the clicked cell (snapped to the strongest flow nearby) of a hydrology job."""
    ratelimit.check("interactive", p.owner, auth.client_ip(request))
    auth.own_job(p, job_id)
    return apart("watershed", _watershed, job_id, req.col, req.row)


def _watershed(job_id: str, col: float, row: float) -> dict:
    from ..processing.patches import patches_to_geojson
    from ..processing.terrain import snap_outlet
    from ..processing.terrain import watershed as basin_mask
    from ..tools.common import display_grid
    from ..tools.terrain import flow_png

    st = storage.job_status(job_id)
    res = storage.job_result(job_id)
    if st["tool"] != "hydrology" or not res:
        raise HTTPException(400, "Run the hydrology step first.")
    npz = storage.artifact_path(job_id, "flow.npz")
    d = np.load(npz)
    acc, direction = d["acc"], d["dir"]
    h, w = acc.shape
    radius = max(3, round(0.02 * max(w, h)))
    clicked = (min(h - 1, max(0, int(row))), min(w - 1, max(0, int(col))))
    outlet = snap_outlet(acc, clicked[1], clicked[0], radius, d["order"] > 0)
    moved = math.hypot(outlet[0] - clicked[0], outlet[1] - clicked[1])
    mask, cells = basin_mask(direction, outlet)
    cell = d["cell"]
    area = float(mask.sum(axis=1) @ cell)
    z, s = d["dem"][mask], d["slope"][mask]
    name = f"basin_{int(outlet[0])}_{int(outlet[1])}.png"  # one picture per outlet cell, whichever machine draws it
    shade = d["shade"] if "shade" in d else display_grid(d["hillshade"])  # jobs saved before the display-size shade
    flow_png(storage.job_dir(job_id) / "artifacts", name, d["dem"], shade, acc, d["order"], mask, outlet)
    storage.save_artifacts(job_id, name)
    r = _raster(res["demFile"], max_pixels=settings().dem_pixels, heights=True)
    fc = None
    out = patches_to_geojson(mask.astype(np.int32), 1, np.array([0.0, area]), r, lambda _i, a: {"name": "Watershed", "area_ha": round(a / 100) / 100})
    if out and r.gw == w and r.gh == h:
        fc = out["fc"]
    from ..tools.terrain import watershed_line

    mean_z = float(np.nanmean(z)) if np.isfinite(z).any() else None
    mean_s = float(np.nanmean(s)) if np.isfinite(s).any() else None
    out_d: dict = {
        "outlet": [int(outlet[1]), int(outlet[0])], "clicked": [clicked[1], clicked[0]], "movedCells": moved, "cells": cells, "areaM2": area,
        "meanElevation": mean_z, "meanSlope": mean_s,
        "markdown": watershed_line(area, mean_z, mean_s) + (
            f" The click was {moved:.3g} cell{'s' if moved != 1 else ''} from the nearest stream, so the outlet was moved onto it." if moved > 0 else
            " Outlet: the clicked cell, on a stream." if bool(d["order"][outlet] > 0) else
            " No stream within reach of the click, so the outlet is the clicked cell (a hillslope basin)."),
        "layer": sign_urls(f"/api/jobs/{job_id}/artifacts/{name}", job_id), "geojson": fc,
    }
    if "facet" in d:  # a D∞ run: the share of each cell's flow that reaches the outlet
        from ..processing.terrain import dinf_dependence

        dep = dinf_dependence(d["facet"], d["share"], int(outlet[0]), int(outlet[1]))
        contributing = float((dep.astype(np.float64) * cell[:, None]).sum())
        major = dep >= 0.5
        major_m2 = float(major.sum(axis=1) @ cell)
        partial = int(((dep > 0) & (dep < 1)).sum())
        mfc = None
        if r.gw == w and r.gh == h and major.any():
            m = patches_to_geojson(major.astype(np.int32), 1, np.array([0.0, major_m2]), r, lambda _i, a: {"name": "D∞ watershed (≥ 50 % of flow)", "area_ha": round(a / 100) / 100})
            mfc = m["fc"] if m else None
        out_d["dinf"] = {"contributingM2": contributing, "majorityM2": major_m2, "partialCells": partial, "geojson": mfc}
        out_d["markdown"] += (f" D∞ (Tarboton 1997): {contributing / 1e6:.4g} km² of flow reaches the outlet (Σ cell area × share of its flow), "
                              f"and {major_m2 / 1e6:.4g} km² sends at least half its flow there; {partial:,} cells split their flow between this outlet and others.")
    return out_d
