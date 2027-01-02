"""Live data connectors (no keys needed).

* Open-Meteo Historical Weather API (ERA5 / ERA5-Land reanalysis),
  https://open-meteo.com/en/docs/historical-weather-api
* NASA POWER daily point API (MERRA-2 / CERES), community AG,
  https://power.larc.nasa.gov/docs/services/api/temporal/daily/
* Earth Search STAC (Element 84) for Sentinel-2 L2A cloud-optimised GeoTIFFs,
  https://earth-search.aws.element84.com/v1
* Microsoft Planetary Computer STAC for Sentinel-1 radiometrically terrain-corrected
  backscatter (collection sentinel-1-rtc, γ⁰ in linear power, 10 m), read through
  short-lived SAS tokens, https://planetarycomputer.microsoft.com/api/stac/v1

The server fetches the data, so the browser needs no cross-origin access.
The parsing functions are pure, so they can be tested on recorded responses.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import numpy as np

OPEN_METEO_VARS = [
    {"id": "precipitation_sum", "label": "Precipitation (mm)"},
    {"id": "temperature_2m_mean", "label": "Mean temperature (°C)"},
    {"id": "temperature_2m_max", "label": "Maximum temperature (°C)"},
    {"id": "temperature_2m_min", "label": "Minimum temperature (°C)"},
    {"id": "relative_humidity_2m_mean", "label": "Mean relative humidity (%)"},
    {"id": "et0_fao_evapotranspiration", "label": "Reference ET₀, FAO-56 (mm)"},
    {"id": "shortwave_radiation_sum", "label": "Solar radiation (MJ/m²)"},
]
POWER_VARS = [
    {"id": "PRECTOTCORR", "label": "Precipitation, bias-corrected (mm/day)"},
    {"id": "T2M", "label": "Temperature at 2 m (°C)"},
    {"id": "T2M_MAX", "label": "Maximum temperature (°C)"},
    {"id": "T2M_MIN", "label": "Minimum temperature (°C)"},
    {"id": "RH2M", "label": "Relative humidity at 2 m (%)"},
    {"id": "ALLSKY_SFC_SW_DWN", "label": "All-sky solar radiation (MJ/m²/day)"},
]
_OM_IDS = {v["id"] for v in OPEN_METEO_VARS}
_POWER_IDS = {v["id"] for v in POWER_VARS}
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
USER_AGENT = "TerraX/2.0 (+https://github.com/khumbemo/terrax)"


def _iso_date(s: Any) -> bool:
    return isinstance(s, str) and bool(_ISO.match(s))


def check_range(lat: float, lon: float, start: str, end: str) -> None:
    if not (abs(lat) <= 90) or not (abs(lon) <= 180):
        raise ValueError("Latitude must be within ±90° and longitude within ±180°.")
    if not _iso_date(start) or not _iso_date(end) or start > end:
        raise ValueError("Choose a start date before the end date (YYYY-MM-DD).")


def _check_vars(vars_: list[str], allowed: set[str]) -> None:
    if not vars_:
        raise ValueError("Choose at least one variable.")
    bad = [v for v in vars_ if v not in allowed]
    if bad:
        raise ValueError(f"Unknown variable: {', '.join(bad)}.")


def open_meteo_url(lat: float, lon: float, start: str, end: str, vars_: list[str]) -> str:
    check_range(lat, lon, start, end)
    _check_vars(vars_, _OM_IDS)
    q = {"latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "start_date": start, "end_date": end, "daily": ",".join(vars_), "timezone": "auto"}
    return f"https://archive-api.open-meteo.com/v1/archive?{urlencode(q)}"


def power_url(lat: float, lon: float, start: str, end: str, vars_: list[str]) -> str:
    check_range(lat, lon, start, end)
    _check_vars(vars_, _POWER_IDS)
    q = {
        "parameters": ",".join(vars_),
        "community": "AG",
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "start": start.replace("-", ""),
        "end": end.replace("-", ""),
        "format": "JSON",
    }
    return f"https://power.larc.nasa.gov/api/temporal/daily/point?{urlencode(q)}"


def _csv_cell(v: Any) -> str:
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return ""
    return _js_num(v)


def _js_num(v: float) -> str:
    """Number as JavaScript's String() writes it (3 not 3.0)."""
    if float(v).is_integer() and abs(v) < 1e21:
        return str(int(v))
    return repr(float(v))


def _col(vid: str, unit: str | None) -> str:
    return f"{vid} ({unit})" if unit else vid


def _f3(v: Any) -> str:
    return f"{v:.3f}" if isinstance(v, (int, float)) else "undefined"


def open_meteo_to_csv(j: Any) -> tuple[str, str]:
    """Open-Meteo archive JSON → (CSV text with a date column plus one column per variable, note)."""
    if isinstance(j, dict) and j.get("error"):
        raise ValueError(f"Open-Meteo: {j.get('reason') or 'request rejected'}")
    daily = j.get("daily") if isinstance(j, dict) else None
    if not isinstance(daily, dict) or not isinstance(daily.get("time"), list):
        raise ValueError("Open-Meteo returned no daily data.")
    units = j.get("daily_units") or {}
    vars_ = [k for k in daily if k != "time"]
    head = ["date", *[_col(v, units.get(v)) for v in vars_]]
    rows = [",".join([t, *[_csv_cell(daily[v][i] if i < len(daily[v]) else None) for v in vars_]]) for i, t in enumerate(daily["time"])]
    elev = j.get("elevation")
    note = (
        f"Open-Meteo Historical Weather API (ERA5/ERA5-Land reanalysis), grid cell centred near {_f3(j.get('latitude'))}°, "
        f"{_f3(j.get('longitude'))}° (model elevation {_js_num(elev) if isinstance(elev, (int, float)) else '?'} m). "
        "Reanalysis is a gridded model estimate, not a station record; local rainfall in hilly terrain can differ considerably."
    )
    return "\n".join([",".join(head), *rows]), note


def power_to_csv(j: Any) -> tuple[str, str]:
    """NASA POWER daily point JSON → (CSV text, note); the fill value −999 becomes empty."""
    if not isinstance(j, dict):
        raise ValueError("NASA POWER returned no data.")
    if j.get("errors"):
        raise ValueError(f"NASA POWER: {'; '.join(map(str, j['errors']))}")
    p = (j.get("properties") or {}).get("parameter")
    if not p:
        msgs = j.get("messages") or []
        raise ValueError(f"NASA POWER returned no data{': ' + '; '.join(msgs) if msgs else '.'}")
    fill = (j.get("header") or {}).get("fill_value", -999)
    vars_ = list(p)
    dates = sorted({d for v in vars_ for d in p[v]})
    params = j.get("parameters") or {}
    head = ["date", *[_col(v, (params.get(v) or {}).get("units")) for v in vars_]]
    rows = []
    for d in dates:
        iso = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
        cells = []
        for v in vars_:
            x = p[v].get(d)
            cells.append("" if x is None or x == fill else _csv_cell(x))
        rows.append(",".join([iso, *cells]))
    coords = (j.get("geometry") or {}).get("coordinates") or []
    lon = _js_num(coords[0]) if len(coords) > 0 else "?"
    lat = _js_num(coords[1]) if len(coords) > 1 else "?"
    note = (
        f"NASA POWER daily point data (community AG; MERRA-2 meteorology and CERES/GEWEX radiation, about 0.5° × 0.625° grid) "
        f"for {lat}°, {lon}°. Values are grid-cell estimates; −999 fill values were left empty."
    )
    return "\n".join([",".join(head), *rows]), note


def fetch_json(url: str, *, method: str = "GET", body: Any = None, timeout: float = 60.0) -> Any:
    import httpx

    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}, follow_redirects=True) as c:
            r = c.request(method, url, json=body)
    except httpx.HTTPError as err:
        raise ValueError(f"Could not reach {httpx.URL(url).host}: {err}") from err
    try:
        data = r.json()
    except ValueError:
        data = None
    if r.status_code >= 400 and not (isinstance(data, dict) and (data.get("error") or data.get("errors") or data.get("messages"))):
        raise ValueError(f"{httpx.URL(url).host} returned HTTP {r.status_code}{_why(data) if isinstance(data, dict) else ''}.")
    if data is None:
        raise ValueError(f"{httpx.URL(url).host} returned a response that is not JSON.")
    return data


# ── Sentinel-2 via STAC ──────────────────────────────────────────────────────

EARTH_SEARCH = "https://earth-search.aws.element84.com/v1"


@dataclass
class StacItem:
    id: str
    datetime: str
    cloud: float | None
    epsg: int | None
    assets: dict[str, dict[str, Any]] = field(default_factory=dict)
    processing_baseline: str | None = None
    platform: str | None = None

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "datetime": self.datetime, "cloud": self.cloud, "epsg": self.epsg, "assets": self.assets, "processingBaseline": self.processing_baseline,
                "platform": self.platform}

    @classmethod
    def from_public(cls, d: dict[str, Any]) -> StacItem:
        return cls(id=str(d["id"]), datetime=str(d.get("datetime", "")), cloud=d.get("cloud"), epsg=d.get("epsg"), assets=d.get("assets") or {}, processing_baseline=d.get("processingBaseline"),
                   platform=d.get("platform") if isinstance(d.get("platform"), str) else None)


def stac_search_body(bbox: list[float], start: str, end: str, max_cloud: float, limit: int = 12) -> dict[str, Any]:
    if not _iso_date(start) or not _iso_date(end) or start > end:
        raise ValueError("Choose a start date before the end date.")
    w, s, e, n = (float(v) for v in bbox)
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError("The search area is not a valid longitude/latitude box.")
    return {
        "collections": ["sentinel-2-l2a"],
        "bbox": [w, s, e, n],
        "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
        "query": {"eo:cloud_cover": {"lt": max_cloud}},
        "sortby": [{"field": "properties.datetime", "direction": "desc"}],
        "limit": limit,
    }


def parse_stac_items(fc: Any) -> list[StacItem]:
    if not isinstance(fc, dict) or not isinstance(fc.get("features"), list):
        raise ValueError("The STAC server returned an unexpected response.")
    out = []
    for f in fc["features"]:
        props = f.get("properties") or {}
        code = props.get("proj:epsg")
        if code is None and isinstance(props.get("proj:code"), str):
            try:
                code = int(re.sub(r"^EPSG:", "", props["proj:code"], flags=re.I))
            except ValueError:
                code = None
        assets = {}
        for k, a in (f.get("assets") or {}).items():
            if not isinstance(a, dict) or not a.get("href"):
                continue
            rb = (a.get("raster:bands") or [{}])[0] or {}
            assets[k] = {"href": a["href"], "scale": rb.get("scale"), "offset": rb.get("offset")}
        cloud = props.get("eo:cloud_cover")
        pb = props.get("s2:processing_baseline")
        out.append(
            StacItem(
                id=str(f.get("id")),
                datetime=str(props.get("datetime") or ""),
                cloud=float(cloud) if isinstance(cloud, (int, float)) else None,
                epsg=int(code) if isinstance(code, (int, float)) else None,
                assets=assets,
                processing_baseline=pb if isinstance(pb, str) else None,
                platform=props["platform"] if isinstance(props.get("platform"), str) else None,
            )
        )
    return out


def reflectance_transform(item: StacItem, asset: str) -> tuple[float, float, str]:
    """Scale and offset that turn digital numbers into surface reflectance."""
    a = item.assets.get(asset) or {}
    if a.get("scale") is not None:
        return float(a["scale"]), float(a.get("offset") or 0), "Reflectance = DN × scale + offset from the STAC raster:bands metadata."
    # ESA processing baseline 04.00 (25 Jan 2022) added BOA_ADD_OFFSET = −1000.
    try:
        pb = float(item.processing_baseline) if item.processing_baseline else math.nan
    except ValueError:
        pb = math.nan
    if pb >= 4:
        return 1e-4, -0.1, "Reflectance = (DN − 1000) / 10,000 (processing baseline ≥ 04.00)."
    return 1e-4, 0.0, "Reflectance = DN / 10,000."


def offset_in_data(blue_dn: np.ndarray, scl: np.ndarray) -> bool | None:
    """Whether the digital numbers still carry ESA's BOA_ADD_OFFSET (+1000), judged from the data itself.

    The STAC metadata can say "offset −0.1" for files whose numbers do not contain it (Earth Search scenes of 2024 with
    baseline 05.10 do: half their red values are below 1000, which would be negative reflectance). Healthy vegetation
    absorbs blue strongly, so its blue surface reflectance is about 0.01–0.06: with the offset in the file its blue
    numbers sit near 1100–1600, without it near 100–600. The median over pixels the scene classes as vegetation
    (SCL 4) against 1000 separates the two widely. None when there are too few such pixels to tell (desert, snow).
    """
    veg = (scl == 4) & (blue_dn > 0)
    if int(veg.sum()) < 50:
        return None
    return bool(np.median(blue_dn[veg]) >= 1000)


S2_BANDS = ["blue", "green", "red", "nir"]
S2_MAX_SIDE = 1500


def _allowed_href(href: str) -> bool:
    # Only public Sentinel-2 COG buckets, so the server cannot be pointed at arbitrary hosts.
    return bool(re.match(r"^https://sentinel-cogs(-[a-z0-9-]+)?\.s3(\.[a-z0-9-]+)?\.amazonaws\.com/", href))


def read_s2_window(item: StacItem, bbox: list[float], out: Path) -> list[str]:
    """Reads B2, B3, B4, B8 (10 m) and SCL (20 m, nearest onto the 10 m grid) for a WGS84 box.

    Writes a 5-band float32 GeoTIFF (reflectance, NaN for no data, SCL codes
    in band 5) to ``out`` and returns notes for the report.
    """
    import rasterio
    from pyproj import Transformer
    from rasterio.enums import Resampling
    from rasterio.windows import Window, from_bounds

    epsg = item.epsg
    if not epsg or not (32601 <= epsg <= 32660 or 32701 <= epsg <= 32760):
        raise ValueError("This scene is not in a WGS84 UTM projection.")
    missing = [k for k in [*S2_BANDS, "scl"] if k not in item.assets]
    if missing:
        raise ValueError(f"The scene lacks assets: {', '.join(missing)}.")
    for k in [*S2_BANDS, "scl"]:
        if not _allowed_href(item.assets[k]["href"]):
            raise ValueError("The scene's files are not on the public Sentinel-2 bucket.")
    w, s, e, n = bbox
    tr = Transformer.from_crs(4326, epsg, always_xy=True)
    xs, ys = tr.transform([w, e, w, e], [s, s, n, n])
    min_e, max_e, min_n, max_n = min(xs), max(xs), min(ys), max(ys)

    env = {"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif", "GDAL_HTTP_MAX_RETRY": "3", "GDAL_HTTP_RETRY_DELAY": "1"}
    notes: list[str] = []
    stack: list[np.ndarray] = []
    with rasterio.Env(**env):
        with rasterio.open(item.assets["blue"]["href"]) as ds:
            win = from_bounds(min_e, min_n, max_e, max_n, ds.transform)
            c0, r0 = max(0, math.floor(win.col_off)), max(0, math.floor(win.row_off))
            c1 = min(ds.width, math.ceil(win.col_off + win.width))
            r1 = min(ds.height, math.ceil(win.row_off + win.height))
            if c1 <= c0 or r1 <= r0:
                raise ValueError("The area does not overlap this scene.")
            gw, gh = c1 - c0, r1 - r0
            if max(gw, gh) > S2_MAX_SIDE:
                raise ValueError(f"The area is {gw} × {gh} pixels at 10 m; choose an area under {S2_MAX_SIDE * 10 // 1000} km across.")
            window = Window(c0, r0, gw, gh)
            transform = ds.window_transform(window)
            crs = ds.crs
        dns = {}
        for k in S2_BANDS:
            with rasterio.open(item.assets[k]["href"]) as ds:
                dns[k] = ds.read(1, window=window).astype(np.float32)
        left, top = transform.c, transform.f
        with rasterio.open(item.assets["scl"]["href"]) as ds:
            sw = from_bounds(left, top - gh * 10, left + gw * 10, top, ds.transform)
            scl = ds.read(1, window=sw, out_shape=(gh, gw), resampling=Resampling.nearest, boundless=True, fill_value=0).astype(np.float32)
    in_data = offset_in_data(dns["blue"], scl)
    for k in S2_BANDS:
        scale, offset, note = reflectance_transform(item, k)
        if in_data is False and offset != 0:
            offset, note = 0.0, (f"Reflectance = DN × {scale:g}. The metadata gives an offset of {offset:g}, but these files do not contain it: over "
                                 "vegetation the blue numbers are far below 1000, where the offset would put them (they would be negative reflectance).")
        elif in_data is True and offset == 0:
            offset, note = -0.1, ("Reflectance = (DN − 1000) / 10,000. The metadata gives no offset, but over vegetation the blue numbers are above "
                                  "1000, which only the processing-baseline offset explains.")
        elif in_data is None:
            note += " (Too little vegetation in the area to check this against the data.)"
        if k == "blue":
            notes.append(note)
        stack.append(np.where(dns[k] == 0, np.nan, dns[k] * np.float32(scale) + np.float32(offset)).astype(np.float32))
    stack.append(np.where(scl == 0, np.nan, scl).astype(np.float32))

    profile = {"driver": "GTiff", "width": gw, "height": gh, "count": 5, "dtype": "float32", "crs": crs, "transform": transform, "nodata": np.nan, "compress": "deflate", "tiled": True}
    with rasterio.open(out, "w", **profile) as dst:
        for i, (band, name) in enumerate(zip(stack, ["blue (B2)", "green (B3)", "red (B4)", "nir (B8)", "scl"], strict=True), start=1):
            dst.write(band, i)
            dst.set_band_description(i, name)
    cloud = _js_num(item.cloud) if item.cloud is not None else "?"
    notes.append(
        f"Sentinel-2 L2A scene {item.id} ({item.datetime[:10]}, {cloud} % cloud over the tile) from Earth Search; "
        "bands B2, B3, B4, B8 at 10 m and SCL (band 5, resampled from 20 m)."
    )
    return notes


S2_COMPOSITE_MAX = 12


def composite_s2(items: list[StacItem], bbox: list[float], out: Path, workdir: Path, read=None) -> dict[str, Any]:
    """Sentinel-2 median composite (see median_composite)."""
    return median_composite(items, bbox, out, workdir, read or read_s2_window, S2_COMPOSITE)


@dataclass
class CompositeSpec:
    """What differs between missions in a median composite."""

    qa_kind: str  # processing.rio.qa_masked kind of the scene files' last band
    band_names: list[str]  # the reflectance bands, in the scene files' order
    source: str  # "Sentinel-2 L2A scenes from Earth Search"
    masked: str  # the masking rule, as a sentence
    scene_notes: int = 1  # leading notes of a scene read (how reflectance was computed), kept from the first scene
    reprojected: str = "Scenes on other UTM grids were reprojected onto the first scene's grid (bilinear for reflectance, nearest for the classification)."


S2_COMPOSITE = CompositeSpec("scl", ["blue (B2)", "green (B3)", "red (B4)", "nir (B8)"], "Sentinel-2 L2A scenes from Earth Search",
                             "the scene's own classification (SCL) marks clear. Masked: SCL 0, 1, 3, 8, 9, 10 and 11 (no data, defective, cloud shadow, clouds, cirrus, snow).")


def _utm_box(bbox: list[float], crs) -> tuple[float, float, float, float]:
    """The box around a WGS84 box in a UTM zone, by its four corners, as the scenes are read (read_s2_window)."""
    from pyproj import Transformer

    w, s, e, n = bbox
    xs, ys = Transformer.from_crs(4326, crs, always_xy=True).transform([w, e, w, e], [s, s, n, n])
    return min(xs), min(ys), max(xs), max(ys)


def median_composite(items: list[StacItem], bbox: list[float], out: Path, workdir: Path, read, spec: CompositeSpec) -> dict[str, Any]:
    """Per-pixel median of the cloud-free observations of several Sentinel-2 L2A scenes over a WGS84 box.

    Each scene is read like a single one (reflectance, offset checked against the data), masked with its own scene
    classification (SCL classes 0, 1, 3, 8, 9, 10, 11: no data, defective, cloud shadow, clouds, cirrus, snow) and,
    when it lies on another grid (another MGRS tile or UTM zone), reprojected onto the first scene's grid (bilinear for
    reflectance, nearest for SCL), after masking, so that no cloud is blended into the clear ground beside it. The image
    covers what any of the scenes covers of the box. The median is taken band by band over the clear observations, as in the usual
    median composites (e.g. Google Earth Engine's ``median()``); band 5 holds the number of clear observations.
    """
    import warnings

    import rasterio
    from rasterio.enums import Resampling
    from rasterio.warp import reproject, transform_bounds

    from ..processing.rio import qa_masked

    if not 2 <= len(items) <= S2_COMPOSITE_MAX:
        raise ValueError(f"Choose between 2 and {S2_COMPOSITE_MAX} scenes for a composite.")
    scenes: list[tuple[StacItem, Path]] = []
    notes: list[str] = []
    skipped: list[str] = []
    for i, item in enumerate(items):
        path = workdir / f"scene_{i}.tif"
        try:
            scene_notes = read(item, bbox, path)
        except ValueError as err:
            skipped.append(f"{item.id} ({err})")
            continue
        if not scenes:
            notes += scene_notes[: spec.scene_notes]  # how reflectance was computed, from the first scene
        scenes.append((item, path))
    if len(scenes) < 2:
        raise ValueError("Fewer than two of the scenes could be read over this area" + (f": {'; '.join(skipped)}" if skipped else "") + ".")
    with rasterio.open(scenes[0][1]) as ref:
        crs, transform, edges = ref.crs, ref.transform, ref.bounds
    # The first scene's cells, continued over what the other scenes cover of the area.
    asked = _utm_box(bbox, crs)
    west, south, east, north = edges
    for _, p in scenes[1:]:
        with rasterio.open(p) as ds:
            b = ds.bounds
            if ds.crs != crs:  # another zone's box lies askew on this grid: no further than the area asked for
                b = transform_bounds(ds.crs, crs, *b)
                b = (max(b[0], asked[0]), max(b[1], asked[1]), min(b[2], asked[2]), min(b[3], asked[3]))
        west, south, east, north = min(west, b[0]), min(south, b[1]), max(east, b[2]), max(north, b[3])
    dx, dy, tiny = transform.a, -transform.e, 1e-6

    def cells(length: float) -> int:
        """Whole cells in a length, and one more where the rest reaches past its middle."""
        return max(0, math.ceil(length - 0.5 - tiny))

    left, up = cells((edges.left - west) / dx), cells((north - edges.top) / dy)
    transform = transform @ rasterio.Affine.translation(-left, -up)
    w, h = cells((east - transform.c) / dx), cells((transform.f - south) / dy)

    nb = len(spec.band_names)

    def on_grid(path: Path, band: int) -> np.ndarray:
        """A band of a scene on the median's grid: the mask band by the nearest cell, a reflectance band without its masked cells."""
        nearest = band == nb + 1
        with rasterio.open(path) as ds:
            a = ds.read(band).astype(np.float32)
            if not nearest:  # before any resampling, which would blend cloud into its clear neighbours
                a[qa_masked(spec.qa_kind, ds.read(nb + 1).astype(np.float32))] = np.nan
            dst = np.full((h, w), np.nan, dtype=np.float32)
            col, row = (ds.transform.c - transform.c) / dx, (transform.f - ds.transform.f) / dy
            same = ds.crs == crs and abs(ds.transform.a - dx) < tiny and abs(-ds.transform.e - dy) < tiny and abs(col - round(col)) < tiny and abs(row - round(row)) < tiny
            if same:  # the same cells, perhaps fewer of them
                dst[round(row) : round(row) + ds.height, round(col) : round(col) + ds.width] = a
                return dst
            reproject(a, dst, src_transform=ds.transform, src_crs=ds.crs, src_nodata=np.nan, dst_transform=transform,
                      dst_crs=crs, dst_nodata=np.nan, resampling=Resampling.nearest if nearest else Resampling.bilinear)
            return dst

    masks = [qa_masked(spec.qa_kind, on_grid(p, nb + 1)) for _, p in scenes]
    bands: list[np.ndarray] = []
    for b in range(1, nb + 1):
        stack = np.stack([np.where(m, np.nan, on_grid(p, b)) for (_, p), m in zip(scenes, masks, strict=True)])
        with warnings.catch_warnings():  # pixels with no clear observation are NaN, as intended
            warnings.simplefilter("ignore", RuntimeWarning)
            bands.append(np.nanmedian(stack, axis=0).astype(np.float32))
        if b == 3:
            clear = np.isfinite(stack).sum(axis=0).astype(np.float32)
    covered = clear > 0
    profile = {"driver": "GTiff", "width": w, "height": h, "count": nb + 1, "dtype": "float32", "crs": crs, "transform": transform, "nodata": np.nan, "compress": "deflate", "tiled": True}
    with rasterio.open(out, "w", **profile) as dst:
        for i, (band, name) in enumerate(zip([*bands, clear], [*spec.band_names, "clear observations"], strict=True), start=1):
            dst.write(band, i)
            dst.set_band_description(i, name)
    dates = sorted(it.datetime[:10] for it, _ in scenes)
    cc = clear[covered]
    notes += [
        f"Median composite of {len(scenes)} {spec.source} ({dates[0]} to {dates[-1]}): for each pixel and band, the median of the observations "
        f"that {spec.masked} Band {nb + 1} is the number of clear observations per pixel.",
        f"Clear observations per pixel: median {float(np.median(cc)) if cc.size else 0:.0f} of {len(scenes)}; {float((~covered).mean()) * 100:.1f} % of pixels had none and are empty (no data).",
        "Each band's median is taken on its own, so a pixel's bands can come from different dates. For indices of one band pair (NDVI) this is the usual practice; "
        "a medoid composite keeps the bands of one date together (Flood 2013).",
    ]
    reached = max(0.0, min(asked[2], transform.c + w * dx) - max(asked[0], transform.c)) * max(0.0, min(asked[3], transform.f) - max(asked[1], transform.f - h * dy))
    share = reached / max((asked[2] - asked[0]) * (asked[3] - asked[1]), 1.0)
    if share < 0.995:
        notes.append(f"The scenes reach over {share * 100:.0f} % of the area you chose; the image ends where they end. Scenes of the neighbouring tile would fill the rest.")
    if len({it.epsg for it, _ in scenes}) > 1:
        notes.append(spec.reprojected)
    if skipped:
        notes.append(f"Left out (could not be read over the area): {'; '.join(skipped)}.")
    return {"notes": notes, "scenes": [it.id for it, _ in scenes], "dates": dates, "clearMedian": float(np.median(cc)) if cc.size else 0.0,
            "emptyShare": float((~covered).mean())}


# ── Sentinel-1 RTC via the Planetary Computer ─────────────────────────────────

PC_STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
PC_SAS_TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc"
S1_MAX_SIDE = 1500


@dataclass
class S1Item:
    id: str
    datetime: str
    orbit_state: str | None
    relative_orbit: int | None
    platform: str | None
    epsg: int | None
    assets: dict[str, dict[str, Any]] = field(default_factory=dict)

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "datetime": self.datetime, "orbitState": self.orbit_state, "relativeOrbit": self.relative_orbit, "platform": self.platform,
                "epsg": self.epsg, "assets": self.assets}

    @classmethod
    def from_public(cls, d: dict[str, Any]) -> S1Item:
        ro = d.get("relativeOrbit")
        return cls(id=str(d["id"]), datetime=str(d.get("datetime", "")), orbit_state=d.get("orbitState"), relative_orbit=int(ro) if isinstance(ro, (int, float)) else None,
                   platform=d.get("platform"), epsg=d.get("epsg"), assets=d.get("assets") or {})


def s1_search_body(bbox: list[float], start: str, end: str, orbit: str | None = None, limit: int = 12) -> dict[str, Any]:
    if not _iso_date(start) or not _iso_date(end) or start > end:
        raise ValueError("Choose a start date before the end date.")
    w, s, e, n = (float(v) for v in bbox)
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError("The search area is not a valid longitude/latitude box.")
    if orbit not in (None, "ascending", "descending"):
        raise ValueError("The orbit direction is ascending or descending.")
    body: dict[str, Any] = {
        "collections": ["sentinel-1-rtc"],
        "bbox": [w, s, e, n],
        "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
        "sortby": [{"field": "properties.datetime", "direction": "desc"}],
        "limit": limit,
    }
    if orbit:
        body["query"] = {"sat:orbit_state": {"eq": orbit}}
    return body


def _epsg_of(props: dict[str, Any]) -> int | None:
    code = props.get("proj:epsg")
    if code is None and isinstance(props.get("proj:code"), str):
        try:
            code = int(re.sub(r"^EPSG:", "", props["proj:code"], flags=re.I))
        except ValueError:
            code = None
    return int(code) if isinstance(code, (int, float)) else None


def parse_s1_items(fc: Any) -> list[S1Item]:
    """Scenes with both VV and VH (single-polarisation scenes cannot give the VH ratio or RVI)."""
    if not isinstance(fc, dict) or not isinstance(fc.get("features"), list):
        raise ValueError("The STAC server returned an unexpected response.")
    out = []
    for f in fc["features"]:
        props = f.get("properties") or {}
        assets = {k: {"href": a["href"]} for k, a in (f.get("assets") or {}).items() if k in ("vv", "vh") and isinstance(a, dict) and a.get("href")}
        if set(assets) != {"vv", "vh"}:
            continue
        ro = props.get("sat:relative_orbit")
        out.append(S1Item(id=str(f.get("id")), datetime=str(props.get("datetime") or ""), orbit_state=props.get("sat:orbit_state"),
                          relative_orbit=int(ro) if isinstance(ro, (int, float)) else None, platform=props.get("platform"), epsg=_epsg_of(props), assets=assets))
    return out


def _allowed_s1_href(href: str) -> bool:
    # Only Azure Blob Storage, where the Planetary Computer keeps its data, so the server cannot be pointed at arbitrary hosts.
    return bool(re.match(r"^https://[a-z0-9]{3,24}\.blob\.core\.windows\.net/[^?#]+\.tiff?$", href))


def sas_token(fetch=None, url: str = PC_SAS_TOKEN) -> str:
    """A short-lived read token for a Planetary Computer collection's storage (Sentinel-1 RTC by default; no account needed)."""
    j = (fetch or fetch_json)(url)
    token = j.get("token") if isinstance(j, dict) else None
    if not isinstance(token, str) or not token:
        raise ValueError(f"The Planetary Computer did not issue a data token{_why(j)}.")
    return token.lstrip("?")


def _why(reply: Any) -> str:
    """The service's own explanation for a refused request, so a failure says what went wrong (never a token's value)."""
    if not isinstance(reply, dict):
        return f" (it answered with {type(reply).__name__})"
    for key in ("error", "message", "messages", "errors", "detail"):
        v = reply.get(key)
        if isinstance(v, dict):
            v = v.get("message") or v.get("code") or v
        if v:
            return f": {str(v)[:300]}"
    return f" (its answer had only: {', '.join(sorted(map(str, reply))[:10]) or 'nothing'})"


def _sign(href: str, token: str) -> str:
    return f"{href}?{token}"


def read_s1_window(item: S1Item, bbox: list[float], out: Path, token: str, match: Path | None = None) -> list[str]:
    """Reads VV and VH (γ⁰, linear power) for a WGS84 box into a 2-band float32 GeoTIFF (NaN for no data).

    With `match`, the window is read onto that GeoTIFF's grid instead (bilinear in linear power), so a second date
    lines up pixel for pixel with the first for change detection.
    """
    import rasterio
    import rasterio.errors
    from pyproj import Transformer
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT
    from rasterio.windows import Window, from_bounds

    for k in ("vv", "vh"):
        if k not in item.assets or not _allowed_s1_href(item.assets[k]["href"]):
            raise ValueError("The scene's files are not on the Planetary Computer's storage.")
    signed = {k: _sign(item.assets[k]["href"], token) for k in ("vv", "vh")}
    env = {"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "GDAL_HTTP_MAX_RETRY": "3", "GDAL_HTTP_RETRY_DELAY": "1"}
    notes: list[str] = []
    bands: list[np.ndarray] = []

    def clean_band(a: np.ndarray, nodata: float | None) -> np.ndarray:
        a = a.astype(np.float32)
        bad = ~np.isfinite(a) | (a <= 0)  # power is positive; RTC marks no data with −32768
        if nodata is not None:
            bad |= a == np.float32(nodata)
        a[bad] = np.nan
        return a

    try:
        with rasterio.Env(**env):
            if match is not None:
                with rasterio.open(match) as ref:
                    crs, transform, gw, gh = ref.crs, ref.transform, ref.width, ref.height
                for k in ("vv", "vh"):
                    with rasterio.open(signed[k]) as ds, WarpedVRT(ds, crs=crs, transform=transform, width=gw, height=gh, resampling=Resampling.bilinear,
                                                                src_nodata=ds.nodata, nodata=np.nan, dtype="float32") as vrt:
                        bands.append(clean_band(vrt.read(1), None))
                notes.append("Read onto the first image's grid (bilinear interpolation in linear power) so the two dates line up pixel for pixel.")
            else:
                with rasterio.open(signed["vv"]) as ds:
                    if ds.crs is None:
                        raise ValueError("The scene has no coordinate reference system.")
                    tr = Transformer.from_crs(4326, ds.crs, always_xy=True)
                    w, s, e, n = bbox
                    xs, ys = tr.transform([w, e, w, e], [s, s, n, n])
                    win = from_bounds(min(xs), min(ys), max(xs), max(ys), ds.transform)
                    c0, r0 = max(0, math.floor(win.col_off)), max(0, math.floor(win.row_off))
                    c1, r1 = min(ds.width, math.ceil(win.col_off + win.width)), min(ds.height, math.ceil(win.row_off + win.height))
                    if c1 <= c0 or r1 <= r0:
                        raise ValueError("The area does not overlap this scene.")
                    gw, gh = c1 - c0, r1 - r0
                    if max(gw, gh) > S1_MAX_SIDE:
                        raise ValueError(f"The area is {gw} × {gh} pixels; choose an area under {S1_MAX_SIDE * 10 // 1000} km across.")
                    window = Window(c0, r0, gw, gh)
                    transform, crs = ds.window_transform(window), ds.crs
                    vv_grid = (ds.transform, ds.width, ds.height)
                    bands.append(clean_band(ds.read(1, window=window), ds.nodata))
                with rasterio.open(signed["vh"]) as ds:
                    if (ds.transform, ds.width, ds.height) != vv_grid or ds.crs != crs:
                        raise ValueError("The scene's VV and VH files are not on the same grid.")
                    bands.append(clean_band(ds.read(1, window=window), ds.nodata))
    except rasterio.errors.RasterioIOError as err:
        raise ValueError(f"Could not read the scene from the Planetary Computer ({err}). Search again for a fresh link.") from err
    if not any(np.isfinite(b).any() for b in bands):
        raise ValueError("The scene has no data over this area.")
    profile = {"driver": "GTiff", "width": gw, "height": gh, "count": 2, "dtype": "float32", "crs": crs, "transform": transform, "nodata": np.nan, "compress": "deflate", "tiled": True}
    with rasterio.open(out, "w", **profile) as dst:
        for i, (band, name) in enumerate(zip(bands, ["VV", "VH"], strict=True), start=1):
            dst.write(band, i)
            dst.set_band_description(i, name)
    orbit = f"{item.orbit_state or '?'} pass, relative orbit {item.relative_orbit if item.relative_orbit is not None else '?'}"
    notes.append(f"Sentinel-1 RTC scene {item.id} ({item.datetime[:10]}, {item.platform or 'Sentinel-1'}, {orbit}) from the Microsoft Planetary Computer: "
                 "γ⁰ backscatter in linear power, radiometrically terrain corrected, 10 m (contains modified Copernicus Sentinel data).")
    return notes


# ── Landsat Collection 2 Level-2 via the Planetary Computer ──────────────────

PC_LANDSAT_SAS_TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/landsat-c2-l2"
LANDSAT_MAX_SIDE = 1500  # 45 km at 30 m
# The Planetary Computer's asset keys (common names, the same for TM, ETM+ and OLI) and the roles TerraX gives them.
LANDSAT_BANDS = [("blue", "blue"), ("green", "green"), ("red", "red"), ("nir08", "nir"), ("swir16", "swir1"), ("swir22", "swir2")]
# Surface reflectance = DN × 0.0000275 − 0.2 (USGS Landsat Collection 2 Level-2 Science Product Guides, LSDS-1618 for
# Landsat 4–7 and LSDS-1619 for 8–9), used when a scene's STAC metadata gives no scale.
USGS_SR_SCALE, USGS_SR_OFFSET = 2.75e-5, -0.2
OLI_PLATFORMS = ("landsat-8", "landsat-9")
SLC_OFF = "2003-05-31"  # Landsat 7's scan line corrector failed on this date


def landsat_search_body(bbox: list[float], start: str, end: str, max_cloud: float, limit: int = 12) -> dict[str, Any]:
    """Tier 1 scenes only: Tier 2 has poorer geolocation, which shows up as false change in time series."""
    body = stac_search_body(bbox, start, end, max_cloud, limit)
    body["collections"] = ["landsat-c2-l2"]
    body["query"]["landsat:collection_category"] = {"eq": "T1"}
    return body


def _allowed_landsat_href(href: str) -> bool:
    # Azure Blob Storage, where the Planetary Computer keeps its data (see _allowed_s1_href); USGS names end in .TIF.
    return bool(re.match(r"^https://[a-z0-9]{3,24}\.blob\.core\.windows\.net/[^?#]+\.(tiff?|TIFF?)$", href))


def _landsat_band_names(platform: str | None) -> list[str]:
    numbers = ["B2", "B3", "B4", "B5", "B6", "B7"] if platform in OLI_PLATFORMS else ["B1", "B2", "B3", "B4", "B5", "B7"]
    return [f"{role} ({n})" for (_, role), n in zip(LANDSAT_BANDS, numbers, strict=True)]


def read_landsat_window(item: StacItem, bbox: list[float], out: Path, token: str) -> list[str]:
    """Reads the six reflective bands (30 m) and QA_PIXEL of a Landsat Collection 2 Level-2 scene for a WGS84 box.

    Writes a 7-band float32 GeoTIFF: surface reflectance (NaN for fill) in the order blue, green, red, NIR, SWIR1,
    SWIR2, and QA_PIXEL in band 7 (TerraX's "landsat" quality mask uses its bits 0–5). Returns notes for the report.
    """
    import rasterio
    import rasterio.errors
    from pyproj import Transformer
    from rasterio.windows import Window, from_bounds

    keys = [k for k, _ in LANDSAT_BANDS] + ["qa_pixel"]
    missing = [k for k in keys if k not in item.assets]
    if missing:
        raise ValueError(f"The scene lacks assets: {', '.join(missing)}.")
    if not all(_allowed_landsat_href(item.assets[k]["href"]) for k in keys):
        raise ValueError("The scene's files are not on the Planetary Computer's storage.")
    signed = {k: _sign(item.assets[k]["href"], token) for k in keys}
    env = {"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "GDAL_HTTP_MAX_RETRY": "3", "GDAL_HTTP_RETRY_DELAY": "1"}
    stack: list[np.ndarray] = []
    scales: set[tuple[float, float]] = set()
    try:
        with rasterio.Env(**env):
            with rasterio.open(signed["red"]) as ds:
                if ds.crs is None:
                    raise ValueError("The scene has no coordinate reference system.")
                tr = Transformer.from_crs(4326, ds.crs, always_xy=True)
                w, s, e, n = bbox
                xs, ys = tr.transform([w, e, w, e], [s, s, n, n])
                win = from_bounds(min(xs), min(ys), max(xs), max(ys), ds.transform)
                c0, r0 = max(0, math.floor(win.col_off)), max(0, math.floor(win.row_off))
                c1, r1 = min(ds.width, math.ceil(win.col_off + win.width)), min(ds.height, math.ceil(win.row_off + win.height))
                if c1 <= c0 or r1 <= r0:
                    raise ValueError("The area does not overlap this scene.")
                gw, gh = c1 - c0, r1 - r0
                if max(gw, gh) > LANDSAT_MAX_SIDE:
                    raise ValueError(f"The area is {gw} × {gh} pixels at 30 m; choose an area under {LANDSAT_MAX_SIDE * 30 // 1000} km across.")
                window = Window(c0, r0, gw, gh)
                grid = (ds.transform, ds.width, ds.height, ds.crs)
                transform, crs = ds.window_transform(window), ds.crs
            for k in keys:
                with rasterio.open(signed[k]) as ds:
                    if (ds.transform, ds.width, ds.height, ds.crs) != grid:
                        raise ValueError(f"The scene's {k} file is not on the same grid as its red band.")
                    dn = ds.read(1, window=window).astype(np.float32)
                if k == "qa_pixel":
                    stack.append(dn)
                    continue
                a = item.assets[k]
                scale, offset = (float(a["scale"]), float(a.get("offset") or 0)) if a.get("scale") is not None else (USGS_SR_SCALE, USGS_SR_OFFSET)
                scales.add((scale, offset))
                stack.append(np.where(dn == 0, np.nan, dn * np.float32(scale) + np.float32(offset)).astype(np.float32))  # 0 is fill
    except rasterio.errors.RasterioIOError as err:
        raise ValueError(f"Could not read the scene from the Planetary Computer ({err}). Search again for a fresh link.") from err
    if not np.isfinite(stack[2]).any():
        raise ValueError("The scene has no data over this area.")
    names = [*_landsat_band_names(item.platform), "qa_pixel"]
    profile = {"driver": "GTiff", "width": gw, "height": gh, "count": len(stack), "dtype": "float32", "crs": crs, "transform": transform, "nodata": np.nan,
               "compress": "deflate", "tiled": True}
    with rasterio.open(out, "w", **profile) as dst:
        for i, (band, name) in enumerate(zip(stack, names, strict=True), start=1):
            dst.write(band, i)
            dst.set_band_description(i, name)
    scale_note = ("Reflectance = DN × " + " / ".join(f"{sc:g} {'+' if off >= 0 else '−'} {abs(off):g}" for sc, off in sorted(scales))
                  + (" from the STAC raster:bands metadata." if all(item.assets[k].get("scale") is not None for k, _ in LANDSAT_BANDS)
                     else " (USGS Collection 2 Level-2 scale factors; the metadata gives none)."))
    platform = (item.platform or "Landsat").replace("landsat-", "Landsat ")
    cloud = _js_num(item.cloud) if item.cloud is not None else "?"
    notes = [scale_note,
             f"{platform} Collection 2 Level-2 scene {item.id} ({item.datetime[:10]}, {cloud} % cloud over the scene) from the Microsoft Planetary Computer: "
             "surface reflectance at 30 m in bands 1–6 (blue, green, red, NIR, SWIR1, SWIR2) and QA_PIXEL in band 7, for TerraX's Landsat cloud mask "
             "(bits 0–5: fill, dilated cloud, cirrus, cloud, cloud shadow, snow). Landsat data courtesy of the U.S. Geological Survey."]
    if item.platform == "landsat-7" and item.datetime[:10] > SLC_OFF:
        notes.append("Landsat 7 after 31 May 2003 (scan line corrector off): about 22 % of each scene is missing in wedge-shaped stripes, which are empty (no data) here.")
    return notes


def landsat_composite_spec(items: list[StacItem]) -> CompositeSpec:
    oli = all(i.platform in OLI_PLATFORMS for i in items)
    return CompositeSpec("landsat", _landsat_band_names(items[0].platform if oli else None) if oli else [r for _, r in LANDSAT_BANDS],
                         "Landsat Collection 2 Level-2 scenes from the Microsoft Planetary Computer",
                         "the scene's QA_PIXEL band marks clear. Masked: QA_PIXEL bits 0–5 (fill, dilated cloud, cirrus, cloud, cloud shadow, snow).",
                         scene_notes=1, reprojected="Scenes on other grids (another WRS-2 path/row or UTM zone) were reprojected onto the first scene's grid "
                                                    "(bilinear for reflectance, nearest for QA_PIXEL).")


def composite_landsat(items: list[StacItem], bbox: list[float], out: Path, workdir: Path, token: str, read=None) -> dict[str, Any]:
    """Per-pixel median of the clear observations of several Landsat scenes (see median_composite)."""
    info = median_composite(items, bbox, out, workdir, read or (lambda it, b, o: read_landsat_window(it, b, o, token)), landsat_composite_spec(items))
    if len({i.platform in OLI_PLATFORMS for i in items}) > 1:
        info["notes"].append("The composite mixes TM/ETM+ and OLI scenes. Their reflectances differ slightly (Roy et al. 2016 give cross-sensor "
                             "transformations); TerraX does not adjust them.")
    if any(i.platform == "landsat-7" and i.datetime[:10] > SLC_OFF for i in items):
        info["notes"].append("Some scenes are Landsat 7 after May 2003 (scan line corrector off); other dates fill their missing stripes.")
    return info
