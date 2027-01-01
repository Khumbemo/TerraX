"""Raster access for the tools: metadata, band reads on a common analysis grid
(no-data → NaN), WGS84 footprint and ground geometry (pixel area and spacing in
metres) so areas and slopes are computed in real units."""

from __future__ import annotations

import hashlib
import math
import os
import tempfile
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import rasterio
import rasterio.windows
from rasterio.enums import Resampling
from rasterio.errors import RasterioIOError
from rasterio.transform import Affine, from_bounds
from rasterio.warp import transform_bounds
from rasterio.windows import Window

from ..config import settings

#: Values software writes for "no data". A file that does not declare one can still contain them; read as heights they make
#: cliffs of thousands of metres at every gap and ruin every statistic, read as reflectance they give a false index.
FILL_VALUES = (-9999.0, -99999.0, -32768.0, -32767.0, -3.4028234663852886e38)


def fill_cells(arrays: list[np.ndarray]) -> tuple[np.ndarray, list[float]]:
    """Cells where every band holds the same fill value: 0, as Sentinel-2 and Landsat products write outside the swath, or
    one of FILL_VALUES. Also the values found. One band alone at 0 can be a measurement, so give every band in use."""
    first = arrays[0]
    out = np.isin(first, np.array((0.0, *FILL_VALUES), dtype=np.float32))
    for a in arrays[1:]:
        out &= a == first
    return out, [float(v) for v in np.unique(first[out])]


#: Mean radius of the WGS84 authalic sphere (equal-area), metres.
R_AUTHALIC = 6371007.1809
RAD = math.pi / 180
WGS84_A = 6378137.0  # semi-major axis (m)
WGS84_E2 = 0.00669437999014
WGS84_E = math.sqrt(WGS84_E2)


def _q(sin_phi):
    es = WGS84_E * sin_phi
    return (1 - WGS84_E2) * (sin_phi / (1 - es * es) - (1 / (2 * WGS84_E)) * np.log((1 - es) / (1 + es)))


Q_POLE = float(_q(1.0))


def ellipsoid_radii(lat_deg):
    """(M, N): the WGS84 meridian radius of curvature and the prime-vertical radius at geodetic latitude φ (m). A degree
    of latitude is M·π/180 of ground, a degree of longitude N·cos φ·π/180 (e.g. Snyder 1987, eqs. 4-18, 4-20)."""
    s2 = np.sin(np.asarray(lat_deg, dtype=np.float64) * RAD) ** 2
    w = 1 - WGS84_E2 * s2
    return WGS84_A * (1 - WGS84_E2) / w**1.5, WGS84_A / np.sqrt(w)


def sin_authalic(lat_deg):
    """sin β (authalic latitude) for geodetic latitude φ (Snyder 1987, eqs. 3-11/3-12)."""
    return _q(np.sin(np.asarray(lat_deg) * RAD)) / Q_POLE


@dataclass
class Meta:
    filename: str
    size_bytes: int
    width: int
    height: int
    bands: int
    nodata: float | None
    bbox: tuple[float, float, float, float] | None
    epsg: int | None
    geographic: bool
    crs_wkt: str | None
    #: [[south, west], [north, east]]
    latlng_bounds: list[list[float]] | None
    pixel_size: tuple[float, float] | None
    band_names: list[str]
    dtype: str
    warnings: list[str] = field(default_factory=list)

    def public(self) -> dict:
        return {
            "filename": self.filename, "sizeBytes": self.size_bytes, "width": self.width, "height": self.height, "bands": self.bands,
            "noData": self.nodata, "bbox": self.bbox, "epsg": self.epsg, "geographic": self.geographic, "latLngBounds": self.latlng_bounds,
            "pixelSize": self.pixel_size, "bandNames": self.band_names, "dtype": self.dtype, "warnings": self.warnings,
        }


def _north_up_grid(t: Affine, width: int, height: int) -> tuple[Affine, int, int] | None:
    """The north-up grid that covers a rotated, sheared or flipped one with cells of the same size; None when the grid is
    north-up already (a tilt of under a tenth of a cell across the whole image is rounding)."""
    turned = abs(t.b) * height > 0.1 * abs(t.a) or abs(t.d) * width > 0.1 * abs(t.e)
    if not turned and t.a > 0 and t.e < 0:
        return None
    xs, ys = zip(*(t * p for p in ((0, 0), (width, 0), (width, height), (0, height))), strict=True)
    dx, dy = math.hypot(t.a, t.d), math.hypot(t.b, t.e)
    if turned:  # square cells of the same area: a side of the old cell is no longer a side of the new one
        dx = dy = math.sqrt(abs(t.a * t.e - t.b * t.d))
    if not dx or not dy:
        return None
    w, h = max(1, math.ceil((max(xs) - min(xs)) / dx - 1e-6)), max(1, math.ceil((max(ys) - min(ys)) / dy - 1e-6))
    return Affine(dx, 0, min(xs), 0, -dy, max(ys)), w, h


#: For whole-number images without a no-data value, a wider type with room for one, for the corners around a turned image.
_WIDER = {"uint8": "int16", "int8": "int16", "uint16": "int32", "int16": "int32"}


#: What elevation files write where they have no data, also when they do not declare it.
_VOID = (-9999.0, -99999.0, -32767.0, -32768.0)


def _undeclared_void(ds) -> float | None:
    low = min((float(np.nanmin(b)) for _, w in ds.block_windows(1) if np.isfinite(b := ds.read(1, window=w).astype(np.float64)).any()), default=0.0)
    return low if low in _VOID or low < -1e30 else None


def _copies(path: Path) -> Path:
    """Where the north-up copy of a file goes: beside an upload, so it is deleted with it; for a person's own file, a temporary folder."""
    full = path.resolve()
    if settings().storage_dir.resolve() in full.parents:
        return path.parent / ".north-up"
    return Path(tempfile.gettempdir()) / "terrax-north-up" / hashlib.sha256(str(full).encode()).hexdigest()[:16]


def north_up(path: Path, heights: bool = False) -> Path:
    """`path`, or for an image whose rows do not run west to east from the north, a north-up copy of it
    (cells copied from the nearest one, so classes, flags and digital numbers keep their values; `heights` are interpolated
    between the four nearest, as copied ones would form steps that a slope is made of; canopy heights are copied, as
    interpolating them would spread crown edges).

    Everything that reads rasters here takes a raster's bounding box as its grid. For a rotated image that box is larger
    than the image, so areas came out too large and slopes too gentle."""
    from rasterio.vrt import WarpedVRT

    with rasterio.open(path) as ds:
        grid = None if ds.transform is None or ds.transform.is_identity else _north_up_grid(ds.transform, ds.width, ds.height)
        if grid is None:
            return path
        out = _copies(path) / (path.stem + (".heights.tif" if heights else ".tif"))
        if out.exists() and out.stat().st_mtime >= path.stat().st_mtime:
            return out
        transform, width, height = grid
        dtype = ds.dtypes[0]
        nodata = void = ds.nodata
        if heights:
            dtype, nodata = ("float64" if dtype == "float64" else "float32"), float("nan")
            void = _undeclared_void(ds) if void is None else void
        elif nodata is None:
            dtype = _WIDER.get(dtype, dtype if np.dtype(dtype).kind == "f" else "float64")
            nodata = float("nan") if np.dtype(dtype).kind == "f" else float(np.iinfo(dtype).min)
        crs = ds.crs or rasterio.crs.CRS.from_epsg(3857)  # without a CRS any will do: both sides are the same plane
        profile = {"driver": "GTiff", "dtype": dtype, "count": ds.count, "crs": ds.crs, "transform": transform, "width": width, "height": height, "nodata": nodata,
                   "tiled": True, "blockxsize": 256, "blockysize": 256, "compress": "deflate", "BIGTIFF": "IF_SAFER"}
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f"{out.stem}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            with WarpedVRT(ds, src_crs=crs, crs=crs, transform=transform, width=width, height=height, resampling=Resampling.bilinear if heights else Resampling.nearest,
                           src_nodata=void, nodata=nodata, dtype=dtype, init_dest_nodata=True) as vrt, rasterio.open(tmp, "w", **profile) as dst:
                for i, d in enumerate(ds.descriptions):
                    if d:
                        dst.set_band_description(i + 1, d)
                for _, win in dst.block_windows(1):
                    dst.write(vrt.read(window=win), window=win)
            os.replace(tmp, out)
        finally:
            tmp.unlink(missing_ok=True)
    return out


@dataclass
class Grid:
    width: int
    height: int
    data: np.ndarray  # float32 (height, width), NaN = no data
    resample_factor: float


def _lossy(ds: rasterio.io.DatasetReader) -> bool:
    return ds.driver in ("JPEG", "WEBP") or (ds.compression is not None and ds.compression.name in ("jpeg", "webp"))


class Raster:
    """An opened GeoTIFF read onto one analysis grid of at most `max_pixels` cells.

    Tools that hold the whole grid in memory use the default budget
    (TERRAX_GRID_PIXELS); tools that work in strips pass the larger
    full-resolution budget (TERRAX_MAX_PIXELS) and read with `read_rows`.
    `heights` marks elevation rasters, which are interpolated when a rotated image is turned north-up.
    """

    def __init__(self, path: Path, filename: str | None = None, max_pixels: int | None = None, heights: bool = False):
        source = Path(path)
        #: The file the pixels are read from: the upload, or its north-up copy.
        self.filename = filename or source.name
        #: The stored file's id, where there is one.
        self.key = self.filename
        #: What the person said about its Sentinel-2 numbers (processing/indices.py, S2_SAID).
        self.s2_offset = "auto"
        try:
            self.path = north_up(source, heights)
        except RasterioIOError:
            raise ValueError(self._damaged()) from None
        limit = max_pixels or settings().grid_pixels
        warnings: list[str] = []
        dtype = nodata = None
        #: What the file says each band shows ("red", "green", "blue", "alpha", "gray", "undefined", …).
        self.colors: tuple[str, ...] = ()
        #: Stored as JPG or WebP, which blur the edges between colours.
        self.lossy = False
        self._fill: float | None = None  # marks the corners around a turned image, unlike a no-data value of the file itself
        if self.path != source:
            with rasterio.open(source) as src:
                dtype, nodata = src.dtypes[0], src.nodata
                self.colors = tuple(c.name for c in src.colorinterp)
                self.lossy = _lossy(src)
                if abs(src.transform.b) > 0 or abs(src.transform.d) > 0:
                    warnings.append("The image is on a rotated grid, so it was turned north-up "
                                    f"({'heights interpolated between the four nearest cells' if heights else 'each cell copied from the nearest one, up to half a cell off'}).")
        with self._open() as ds:
            if self.path == source:
                dtype, nodata = ds.dtypes[0], ds.nodata
                self.colors = tuple(c.name for c in ds.colorinterp)
                self.lossy = _lossy(ds)
            elif nodata is None and ds.nodata is not None and not math.isnan(ds.nodata):
                self._fill = float(ds.nodata)
            bbox = pixel = None
            georef = ds.transform is not None and not ds.transform.is_identity
            if georef:
                b = ds.bounds
                bbox = (b.left, b.bottom, b.right, b.top)
                pixel = (abs(ds.transform.a), abs(ds.transform.e))
            else:
                warnings.append("The file has no georeferencing, so it cannot be placed on the map or measured in real units.")
            crs = ds.crs
            epsg = crs.to_epsg() if crs else None
            geographic = bool(crs and crs.is_geographic) or (crs is None and bbox is not None and _looks_geographic(bbox))
            latlng = None
            if bbox:
                try:
                    if geographic:
                        if epsg not in (4326, None):
                            warnings.append(f"Geographic CRS EPSG:{epsg} was treated as WGS84 (offset is usually under a few metres).")
                        if bbox[0] < -180.001 or bbox[2] > 180.001 or bbox[1] < -90.001 or bbox[3] > 90.001:
                            raise ValueError("outside the globe")
                        latlng = [[bbox[1], bbox[0]], [bbox[3], bbox[2]]]
                    elif crs is not None:
                        w, s, e, n = transform_bounds(crs, "EPSG:4326", *bbox, densify_pts=21)
                        latlng = [[s, w], [n, e]]
                    else:
                        warnings.append("The file declares no coordinate reference system, so its footprint cannot be drawn on the map.")
                except Exception:  # any CRS failure only loses the footprint
                    warnings.append(f"EPSG:{epsg} could not be converted to WGS84 for the map footprint." if epsg else "The file uses a custom projection that could not be converted to WGS84 for the map footprint.")
            total = ds.width * ds.height
            scale = math.sqrt(limit / total) if total > limit else 1.0
            self.gw = max(1, round(ds.width * scale))
            self.gh = max(1, round(ds.height * scale))
            if scale < 1:
                warnings.append(f"The {ds.width}×{ds.height} raster was resampled to {self.gw}×{self.gh} (nearest neighbour) for analysis.")
            self.crs = crs
            self.meta = Meta(
                filename=self.filename, size_bytes=source.stat().st_size, width=ds.width, height=ds.height, bands=ds.count,
                nodata=None if nodata is None or math.isnan(nodata) else float(nodata),
                bbox=bbox, epsg=epsg, geographic=geographic or epsg == 4326, crs_wkt=crs.to_wkt() if crs else None, latlng_bounds=latlng,
                pixel_size=pixel, band_names=[d or f"Band {i + 1}" for i, d in enumerate(ds.descriptions)], dtype=dtype or ds.dtypes[0], warnings=warnings,
            )

    def _damaged(self) -> str:
        return f"{self.filename} is incomplete or damaged: part of the image could not be read. Download or export it again, then upload it again."

    @contextmanager
    def _open(self):
        try:
            with rasterio.open(self.path) as ds:
                yield ds
        except RasterioIOError:
            raise ValueError(self._damaged()) from None

    @property
    def transform(self):
        """Affine transform of the analysis grid."""
        if not self.meta.bbox:
            return None
        return from_bounds(*self.meta.bbox, self.gw, self.gh)

    @property
    def resample_factor(self) -> float:
        """Original pixels per analysis-grid cell (1 at full resolution)."""
        return (self.meta.width * self.meta.height) / (self.gw * self.gh)

    def _check_bands(self, indices: list[int]) -> None:
        n = self.meta.bands
        for i in indices:
            if i < 0 or i >= n:
                raise ValueError(f"Band {i + 1} does not exist; the file has {n} band{'' if n == 1 else 's'}.")

    def _clean(self, a: np.ndarray) -> np.ndarray:
        a = a.astype(np.float32, copy=False)
        bad = ~np.isfinite(a)
        if self.meta.nodata is not None:
            bad |= a == np.float32(self.meta.nodata)
        if self._fill is not None:
            bad |= a == np.float32(self._fill)
        a[bad] = np.nan
        return a

    def read_bands(self, indices: list[int]) -> list[Grid]:
        """Reads 0-based bands onto the whole analysis grid as float32 with NaN for no data."""
        self._check_bands(indices)
        out = []
        with self._open() as ds:
            for i in indices:
                a = self._clean(ds.read(i + 1, out_shape=(self.gh, self.gw), resampling=Resampling.nearest, masked=False))
                out.append(Grid(self.gw, self.gh, a, self.resample_factor))
        return out

    def pixel(self, col: int, row: int) -> list[float | None]:
        """Every band's value at one full-resolution pixel (None for no data)."""
        with self._open() as ds:
            v = self._clean(ds.read(window=Window(col, row, 1, 1), masked=False)).reshape(-1)
        return [None if not np.isfinite(x) else float(x) for x in v]

    def overview(self, indices: list[int], max_side: int = 1024) -> list[np.ndarray]:
        """A decimated read of whole bands (at most `max_side` cells a side), for checks that only need a sample."""
        self._check_bands(indices)
        k = max(1.0, max(self.meta.width, self.meta.height) / max_side)
        shape = (max(1, round(self.meta.height / k)), max(1, round(self.meta.width / k)))
        with self._open() as ds:
            return [self._clean(ds.read(i + 1, out_shape=shape, resampling=Resampling.nearest, masked=False)) for i in indices]

    def read_window(self, indices: list[int], col0: int, row0: int, col1: int, row1: int, max_pixels: int | None = None) -> tuple[list[np.ndarray], int]:
        """Full-resolution pixels [row0:row1, col0:col1] (clipped to the file) of 0-based bands, and the decimation step.

        The step is 1 unless the window exceeds `max_pixels` (default TERRAX_MAX_PIXELS); then every step-th
        pixel is read, so array index (i, j) is file pixel (row0 + i * step, col0 + j * step).
        """
        self._check_bands(indices)
        col0, row0 = max(0, col0), max(0, row0)
        col1, row1 = min(self.meta.width, col1), min(self.meta.height, row1)
        if col1 <= col0 or row1 <= row0:
            return [np.full((0, 0), np.nan, np.float32) for _ in indices], 1
        limit = max_pixels or settings().max_pixels
        w, h = col1 - col0, row1 - row0
        step = max(1, math.ceil(math.sqrt(w * h / limit))) if w * h > limit else 1
        with self._open() as ds:
            if step == 1:
                return [self._clean(ds.read(i + 1, window=Window(col0, row0, w, h), masked=False)) for i in indices], 1
            # Strips of whole step-aligned rows at full resolution, keeping every step-th row and column.
            rows = max(step, (4_000_000 // w) // step * step)
            out = []
            for i in indices:
                parts = [ds.read(i + 1, window=Window(col0, r, w, min(rows, row1 - r)), masked=False)[::step, ::step] for r in range(row0, row1, rows)]
                out.append(self._clean(np.concatenate(parts)))
            return out, step

    def read_rows(self, indices: list[int], r0: int, r1: int) -> list[np.ndarray]:
        """Analysis-grid rows r0..r1 (exclusive) of 0-based bands, float32 with NaN for no data.

        Each call opens its own dataset handle, so strips can be read from
        several threads at once. At full resolution this is a plain windowed
        read; on a resampled grid the window covers the same fraction of the
        file, so the strips together equal one whole-grid read.
        """
        self._check_bands(indices)
        sy = self.meta.height / self.gh
        window = Window(0, r0 * sy, self.meta.width, (r1 - r0) * sy)
        with self._open() as ds:
            return [self._clean(ds.read(i + 1, window=window, out_shape=(r1 - r0, self.gw), resampling=Resampling.nearest, masked=False)) for i in indices]


def _looks_geographic(bbox) -> bool:
    return -180.001 <= bbox[0] <= 180.001 and -180.001 <= bbox[2] <= 180.001 and -90.001 <= bbox[1] <= 90.001 and -90.001 <= bbox[3] <= 90.001


def same_grid(a: Meta, b: Meta) -> bool:
    """True when two rasters share a grid closely enough for pixel-by-pixel comparison."""
    if a.width != b.width or a.height != b.height:
        return False
    if not a.bbox or not b.bbox:
        return not a.bbox and not b.bbox
    tol = max(a.pixel_size or (0, 0)) / 2
    return all(abs(x - y) <= tol for x, y in zip(a.bbox, b.bbox, strict=True)) and a.epsg == b.epsg


def warp_to_grid(src: Path, target: Path, out: Path, nearest: bool = False, void: float | None = None) -> bool:
    """Resamples `src` onto `target`'s grid (CRS, extent, pixel size) as a new GeoTIFF, block by block, with bilinear
    interpolation, or nearest neighbour when `nearest` (for bands that must keep their exact values: class or bit-flag
    masks, dB); the data type is kept (so Landsat digital numbers stay recognisable). False when there is nothing
    to resample: either file lacks a CRS, or the result has no data (the images do not overlap). `void` is a no-data value the
    file holds but does not declare."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT

    with rasterio.open(target) as t:
        crs, transform, width, height = t.crs, t.transform, t.width, t.height
    with rasterio.open(src) as s:
        if crs is None or s.crs is None:
            return False
        floating = np.dtype(s.dtypes[0]).kind == "f"
        nodata = float("nan") if floating else s.nodata if s.nodata is not None else 0 if void is None else void
        profile = {"driver": "GTiff", "dtype": s.dtypes[0], "count": s.count, "crs": crs, "transform": transform, "width": width, "height": height,
                   "nodata": nodata, "tiled": True, "blockxsize": 256, "blockysize": 256, "compress": "deflate"}
        found = False
        with WarpedVRT(s, crs=crs, transform=transform, width=width, height=height, resampling=Resampling.nearest if nearest else Resampling.bilinear,
                        src_nodata=s.nodata if void is None else void, nodata=nodata) as vrt, \
                rasterio.open(out, "w", **profile) as d:
            for _, win in d.block_windows(1):
                block = vrt.read(window=win)
                found = found or bool((np.isfinite(block) if floating else block != nodata).any())
                d.write(block, window=win)
    return found


@dataclass
class Checked:
    """What `usable` found in the part of a one-band map that lies over an image."""

    path: Path  #: the map, or a copy of that part with the unusable values removed
    left_out: list[float]  #: unusable values (the first few found, ascending)
    kinds: int  #: how many different unusable values, counted up to MANY_VALUES + 1
    top: float  #: the highest usable value (NaN without any)
    whole: bool  #: every usable value is a whole number


#: More different unusable values than this are a measurement in another unit, not codes.
MANY_VALUES = 5
_CHECK_CELLS = 4_000_000


def _part_over(ds, target: Raster) -> Window:
    """The cells of `ds` that lie over `target`, with a margin; the whole file where that cannot be worked out."""
    whole = Window(0, 0, ds.width, ds.height)
    if ds.crs is None or target.crs is None or not target.meta.bbox:
        return whole
    try:
        box = transform_bounds(target.crs, ds.crs, *target.meta.bbox, densify_pts=21)
        w = rasterio.windows.from_bounds(*box, transform=ds.transform)
    except Exception:  # any CRS failure only costs reading more of the map
        return whole
    if not all(math.isfinite(v) for v in (w.col_off, w.row_off, w.width, w.height)):
        return whole
    c0, r0 = max(0, math.floor(w.col_off) - 4), max(0, math.floor(w.row_off) - 4)
    c1, r1 = min(ds.width, math.ceil(w.col_off + w.width) + 4), min(ds.height, math.ceil(w.row_off + w.height) + 4)
    return Window(c0, r0, c1 - c0, r1 - r0) if c1 > c0 and r1 > r0 else whole


@contextmanager
def usable(path: Path, target: Raster, ok: Callable[[np.ndarray], np.ndarray]) -> Iterator[Checked]:
    """The first band of a map, for laying over `target`, without the values `ok` refuses.

    Maps are averaged onto the image's grid. A gap marked with a code the file does not declare (−9999, 65535, a class for
    water) would be averaged in like a measurement, so it has to go before that, cell by cell, not after."""
    with rasterio.open(path) as ds, tempfile.TemporaryDirectory(prefix="terrax-map-") as folder:
        part = _part_over(ds, target)
        step = max(1, _CHECK_CELLS // max(1, part.width))
        rows = [Window(part.col_off, r, part.width, min(step, part.row_off + part.height - r)) for r in range(part.row_off, part.row_off + part.height, step)]

        def read(win: Window) -> tuple[np.ndarray, np.ndarray]:
            a = ds.read(1, window=win, masked=True)
            v = a.data.astype(np.float64)
            return v, ~np.ma.getmaskarray(a) & np.isfinite(v)

        codes: set[float] = set()
        top, whole = -math.inf, True
        for win in rows:
            v, there = read(win)
            good = there & ok(v)
            if len(codes) <= MANY_VALUES:
                codes.update(np.unique(v[there & ~good])[: MANY_VALUES + 1].tolist())
            if good.any():
                top = max(top, float(v[good].max()))
                whole = whole and bool((v[good] == np.round(v[good])).all())
        out = Checked(path, sorted(codes)[:MANY_VALUES], min(len(codes), MANY_VALUES + 1), top if math.isfinite(top) else math.nan, whole)
        if codes:
            out.path = Path(folder) / "map.tif"
            profile = {"driver": "GTiff", "dtype": "float32", "count": 1, "crs": ds.crs, "transform": rasterio.windows.transform(part, ds.transform), "width": part.width,
                       "height": part.height, "nodata": math.nan, "tiled": True, "blockxsize": 256, "blockysize": 256, "compress": "deflate", "BIGTIFF": "IF_SAFER"}
            with rasterio.open(out.path, "w", **profile) as dst:
                for win in rows:
                    v, there = read(win)
                    dst.write(np.where(there & ok(v), v, np.nan).astype(np.float32), 1, window=Window(0, win.row_off - part.row_off, win.width, win.height))
        yield out


#: No height, biomass or class value is this low; codes for "no data" are (−999, −9999, −32768, −3.4e38).
NO_DATA_BELOW = -999.0


def left_out_note(name: str, c: Checked, why: str) -> str:
    shown = ", ".join(f"{v:g}".replace("-", "−") for v in c.left_out) + (" and more" if c.kinds > len(c.left_out) else "")
    return f"{name} holds the value{'s' if c.kinds > 1 else ''} {shown}, {why}; cells with {'them' if c.kinds > 1 else 'it'} were taken as no data."


def is_utm(epsg: int | None) -> bool:
    return epsg is not None and (32601 <= epsg <= 32660 or 32701 <= epsg <= 32760)


@dataclass
class Ground:
    """Cell area (m²) and spacing (m) per analysis-grid row."""

    cell_area: np.ndarray  # (height,)
    dx: np.ndarray  # (height,)
    dy: np.ndarray  # (height,)
    note: str

    def area_grid(self, width: int) -> np.ndarray:
        return np.repeat(self.cell_area[:, None], width, axis=1)


def ground_geometry(meta: Meta, width: int, height: int) -> Ground | None:
    """Ground geometry, or None when the CRS has no known ground units.

    Geographic cells use exact WGS84 ellipsoid areas (via authalic latitude);
    Web Mercator cells are measured on the ellipsoid at their latitude; UTM cells keep their grid
    spacing (scale 0.9996–1.001, so distances and slopes are within 0.1 %) but take
    their areas from the ellipsoid, since areas go with the scale's square and grid
    areas would be up to about 0.2 % off near a zone's edge; any other projected CRS
    is measured geodesically row by row.
    """
    if not meta.bbox or not meta.pixel_size:
        return None
    minx, miny, maxx, maxy = meta.bbox
    cw = (maxx - minx) / width
    ch = (maxy - miny) / height
    rows = np.arange(height)
    if meta.geographic:
        if miny < -90.001 or maxy > 90.001:
            return None
        top = maxy - rows * ch
        bottom = maxy - (rows + 1) * ch
        lat = maxy - (rows + 0.5) * ch
        area = R_AUTHALIC * R_AUTHALIC * cw * RAD * np.abs(sin_authalic(top) - sin_authalic(bottom))
        m_rad, n_rad = ellipsoid_radii(lat)  # spacing on the ellipsoid (a sphere would be up to 0.6 % off, so slopes too)
        return Ground(area, n_rad * np.cos(lat * RAD) * cw * RAD, m_rad * ch * RAD,
                      "Pixel areas are exact WGS84 ellipsoid cell areas (authalic latitude), and pixel spacing uses the ellipsoid's radii of curvature, both varying with latitude.")
    if meta.epsg in (3857, 900913):
        y = maxy - (rows + 0.5) * ch
        lat = 2 * np.arctan(np.exp(y / 6378137)) - math.pi / 2
        # x = a λ and dy/dφ = a / cos φ, with geodetic latitude: a metre of the map is N cos φ / a of ground east and M cos φ / a north.
        m_rad, n_rad = ellipsoid_radii(np.degrees(lat))
        c = np.cos(lat) / WGS84_A
        return Ground(cw * ch * c**2 * m_rad * n_rad, cw * c * n_rad, ch * c * m_rad, "Web Mercator pixel sizes were measured on the WGS84 ellipsoid at each row's latitude.")
    if is_utm(meta.epsg) and meta.crs_wkt:
        g = _geodesic_ground(meta, width, height, cw, ch)
        if g is not None:
            spread = float(g.cell_area.max() / g.cell_area.min() - 1) if g.cell_area.min() > 0 else 0.0
            mean_k2 = float(cw * ch * height / g.cell_area.sum())
            return Ground(g.cell_area, np.full(height, cw), np.full(height, ch),
                          f"Cell areas are WGS84 ellipsoid areas from the UTM grid (EPSG:{meta.epsg}), {(1 / mean_k2 - 1) * 100:+.3f} % against grid areas here "
                          f"(the grid's scale varies across a zone); they vary by {spread * 100:.2g} % across the raster. Distances use the grid spacing (within 0.1 %).")
    if meta.crs_wkt:
        return _geodesic_ground(meta, width, height, cw, ch)
    return None


def _geodesic_ground(meta: Meta, width: int, height: int, cw: float, ch: float, samples: int = 17) -> Ground | None:
    """Ground geometry for any other projected CRS, measured on the WGS84 ellipsoid.

    In each row, cells at `samples` columns are mapped to longitude/latitude; the geodesic lengths of their
    east and north sides give the spacing, and side lengths × sin(angle between them) the area. The row mean is
    used, so this handles any linear unit (metres, feet) and the projection's own scale distortion.
    """
    from pyproj import CRS, Geod, Transformer

    try:
        tr = Transformer.from_crs(CRS.from_wkt(meta.crs_wkt or ""), "EPSG:4326", always_xy=True)
    except Exception:
        return None
    minx, _, _, maxy = meta.bbox or (0.0, 0.0, 0.0, 0.0)
    cols = np.unique(np.linspace(0, width - 1, min(samples, width)).round()).astype(np.float64)
    rows = np.arange(height, dtype=np.float64)
    c, r = np.meshgrid(cols, rows)
    x, y = minx + c * cw, maxy - r * ch  # each cell's north-west corner
    lon0, lat0 = tr.transform(x, y)
    lon_e, lat_e = tr.transform(x + cw, y)
    lon_s, lat_s = tr.transform(x, y - ch)
    if not (np.isfinite(lon0).all() and np.isfinite(lon_e).all() and np.isfinite(lon_s).all()):
        return None
    geod = Geod(ellps="WGS84")
    az_e, _, dx = geod.inv(lon0, lat0, lon_e, lat_e)
    az_s, _, dy = geod.inv(lon0, lat0, lon_s, lat_s)
    area = dx * dy * np.abs(np.sin(np.radians(np.asarray(az_s) - np.asarray(az_e))))
    spread = float(area.max(axis=1).max() / area.min(axis=1).min() - 1) if area.size and area.min() > 0 else 0.0
    unit = CRS.from_wkt(meta.crs_wkt or "").axis_info[0].unit_name if meta.crs_wkt else "unit"
    note = (f"Pixel sizes were measured on the WGS84 ellipsoid from the file's projection ({f'EPSG:{meta.epsg}' if meta.epsg else 'custom CRS'}, units: {unit}), "
            f"per row; cell areas vary by {spread * 100:.2g} % across the raster.")
    return Ground(area.mean(axis=1), np.asarray(dx).mean(axis=1), np.asarray(dy).mean(axis=1), note)


# ── Cloud and quality masks ──────────────────────────────────────────────────
# Sentinel-2 L2A Scene Classification (SCL): 0 no data, 1 saturated/defective,
# 3 cloud shadow, 8/9 cloud, 10 thin cirrus, 11 snow/ice (ESA L2A product definition).
# Landsat Collection 2 QA_PIXEL bits 0–5: fill, dilated cloud, cirrus, cloud,
# cloud shadow, snow (USGS LSDS-1619).

QA_KINDS = {
    "scl": {"label": "Sentinel-2 SCL", "rule": "SCL classes 0, 1, 3, 8, 9, 10 and 11 (no data, defective, cloud shadow, clouds, cirrus, snow)"},
    "landsat": {"label": "Landsat QA_PIXEL", "rule": "QA_PIXEL bits 0–5 (fill, dilated cloud, cirrus, cloud, cloud shadow, snow)"},
}
SCL_MASKED = np.array([0, 1, 3, 8, 9, 10, 11])


def qa_masked(kind: str, q: np.ndarray) -> np.ndarray:
    bad = ~np.isfinite(q)
    qi = np.where(bad, 0, np.round(q)).astype(np.int64)
    if kind == "scl":
        return bad | np.isin(qi, SCL_MASKED)
    return bad | ((qi & 0b111111) != 0)


def apply_qa(raster: Raster, grids: list[Grid], qa: dict) -> tuple[float, str]:
    """Sets masked cells to NaN in every grid; returns the masked share and a note."""
    (q,) = raster.read_bands([qa["band"]])
    m = qa_masked(qa["kind"], q.data)
    for g in grids:
        g.data[m] = np.nan
    frac = float(m.mean()) if m.size else 0.0
    return frac, f"Quality mask from band {qa['band'] + 1} ({QA_KINDS[qa['kind']]['rule']}) removed {frac * 100:.1f} % of pixels."


def grid_to_lonlat_arrays(raster: Raster, width: int, height: int):
    """Vectorised (cols, rows) on an analysis grid of width × height → (lon, lat) arrays (unrounded), or None without a CRS."""
    meta = raster.meta
    if not meta.bbox or (not meta.geographic and raster.crs is None):
        return None
    minx, miny, maxx, maxy = meta.bbox
    cw, ch = (maxx - minx) / width, (maxy - miny) / height
    if meta.geographic:
        return lambda cols, rows: (minx + np.asarray(cols, dtype=np.float64) * cw, maxy - np.asarray(rows, dtype=np.float64) * ch)
    from pyproj import Transformer

    tr = Transformer.from_crs(raster.crs, "EPSG:4326", always_xy=True)

    def f(cols, rows):
        lon, lat = tr.transform(minx + np.asarray(cols, dtype=np.float64) * cw, maxy - np.asarray(rows, dtype=np.float64) * ch)
        return np.asarray(lon, dtype=np.float64), np.asarray(lat, dtype=np.float64)

    return f


def grid_to_lonlat(raster: Raster, width: int, height: int):
    """(col, row) on an analysis grid of width × height → [lon, lat] (7 decimals), or None without a CRS."""
    many = grid_to_lonlat_arrays(raster, width, height)
    if many is None:
        return None

    def f(col, row):
        lon, lat = many([col], [row])
        return [round(float(lon[0]), 7), round(float(lat[0]), 7)]

    return f
