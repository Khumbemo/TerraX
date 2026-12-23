"""Land survey: reads boundary, traverse and point files and measures them.

Areas, perimeters, leg distances and bearings are geodesic values on the WGS84
ellipsoid (Karney 2013, "Algorithms for geodesics", via PROJ/pyproj), valid for
features of any size. Shapefiles are read with GeoPandas and reprojected to
WGS84 from their .prj.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from pyproj import Geod, Transformer

from .stats import fmt
from .table import decode_text, excel_rows, is_workbook

GEOD = Geod(ellps="WGS84")
ACRE_M2 = 4046.8564224


# ── Parsing ──────────────────────────────────────────────────────────────────


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _all(root, name):
    return [e for e in root.iter() if _local(e.tag) == name]


def _first(root, name):
    return next(iter(_all(root, name)), None)


def _text(e) -> str:
    return (e.text or "").strip() if e is not None else ""


def _xml(src: bytes, filename: str):
    try:
        return ET.fromstring(src)
    except ET.ParseError:
        raise ValueError(f"{filename} is not valid XML.") from None


def _kml_coords(s: str) -> list[list[float]]:
    out = []
    for t in s.split():
        p = t.split(",")
        try:
            v = [float(x) for x in p]
        except ValueError:
            continue
        if len(v) >= 2 and all(math.isfinite(x) for x in v[:2]):
            out.append(v[:3] if len(v) >= 3 and math.isfinite(v[2]) else v[:2])
    return out


def parse_kml(src: bytes, filename: str) -> dict:
    root = _xml(src, filename)
    feats = []
    for i, pm in enumerate(_all(root, "Placemark")):
        name = _text(_first(pm, "name")) or f"Placemark {i + 1}"
        for poly in _all(pm, "Polygon"):
            outer_el = _first(poly, "outerBoundaryIs") or poly
            outer = _first(outer_el, "coordinates")
            inners = [_kml_coords(_text(_first(ib, "coordinates"))) for ib in _all(poly, "innerBoundaryIs")]
            if outer is not None:
                feats.append({"type": "Feature", "properties": {"name": name}, "geometry": {"type": "Polygon", "coordinates": [_kml_coords(_text(outer)), *inners]}})
        for ls in _all(pm, "LineString"):
            feats.append({"type": "Feature", "properties": {"name": name}, "geometry": {"type": "LineString", "coordinates": _kml_coords(_text(_first(ls, "coordinates")))}})
        for track in _all(pm, "Track"):  # gx:Track, a path recorded by a phone: "lon lat height" at each time
            line = [c for w in _all(track, "coord") for c in _kml_coords(",".join(_text(w).split()))]
            if line:
                feats.append({"type": "Feature", "properties": {"name": name}, "geometry": {"type": "LineString", "coordinates": line} if len(line) > 1 else {"type": "Point", "coordinates": line[0]}})
        for pt in _all(pm, "Point"):
            c = _kml_coords(_text(_first(pt, "coordinates")))
            if c:
                feats.append({"type": "Feature", "properties": {"name": name}, "geometry": {"type": "Point", "coordinates": c[0]}})
    return {"type": "FeatureCollection", "features": feats}


def parse_gpx(src: bytes, filename: str) -> dict:
    root = _xml(src, filename)

    def pt(e):
        lat, lon = float(e.get("lat")), float(e.get("lon"))
        ele = _text(_first(e, "ele"))
        try:
            z = float(ele)
            return [lon, lat, z] if ele != "" and math.isfinite(z) else [lon, lat]
        except ValueError:
            return [lon, lat]

    feats = []
    for i, trk in enumerate(_all(root, "trk")):
        name = _text(_first(trk, "name")) or f"Track {i + 1}"
        for seg in _all(trk, "trkseg"):
            feats.append({"type": "Feature", "properties": {"name": name}, "geometry": {"type": "LineString", "coordinates": [pt(p) for p in _all(seg, "trkpt")]}})
    for i, rte in enumerate(_all(root, "rte")):
        feats.append({"type": "Feature", "properties": {"name": _text(_first(rte, "name")) or f"Route {i + 1}"}, "geometry": {"type": "LineString", "coordinates": [pt(p) for p in _all(rte, "rtept")]}})
    wpts = [w for w in _all(root, "wpt")]
    if wpts:
        feats.append({"type": "Feature", "properties": {"name": "Waypoints"}, "geometry": {"type": "MultiPoint", "coordinates": [pt(w) for w in wpts]}})
    return {"type": "FeatureCollection", "features": feats}


_DMS = re.compile(r"""^\s*([NSEW])?\s*([+-]?\d+(?:[.,]\d+)?)\s*(?:°|º|d|\s|:)?\s*(?:(\d+(?:[.,]\d+)?)\s*(?:'|′|m|\s|:)?\s*(?:(\d+(?:[.,]\d+)?)\s*(?:"|″|''|s)?)?)?\s*([NSEW])?\s*$""", re.I)


def parse_degrees(s: str, axis: str) -> float | None:
    """A latitude or longitude as decimal degrees from "25.67", "25,67", "-25.67", "25.67N", "S 25.67", "25°40'12\"N", "25 40 12.3 N" or "25:40:12".
    A hemisphere letter must suit the axis (N/S for latitude, E/W for longitude); S and W make the value negative."""
    s = (s or "").strip().replace("−", "-")
    if not s:
        return None
    m = _DMS.match(s)
    if not m:
        return None
    h1, d, mi, se, h2 = m.groups()
    if h1 and h2:
        return None
    hemi = (h1 or h2 or "").upper()
    if hemi and hemi not in ("NS" if axis == "lat" else "EW"):
        return None
    num = lambda x: float(x.replace(",", ".")) if x else 0.0
    deg, mins, secs = num(d), num(mi), num(se)
    if mins >= 60 or secs >= 60 or ((mi or se) and "." in d.replace(",", ".")):
        return None
    v = abs(deg) + mins / 60 + secs / 3600
    neg = d.strip().startswith("-") or hemi in ("S", "W")
    return -v if neg else v


def _header_key(h: str | None) -> str:
    """A header reduced to letters, without units in brackets: "Latitude (deg)" → "latitude", "LAT_DD" → "latdd"."""
    return re.sub(r"[^a-z]", "", re.sub(r"\(.*?\)|\[.*?\]", "", (h or "").lower()))


_LAT_KEYS = {"lat", "latitude", "latdd", "latdeg", "latdecimal", "y", "northingdd", "gpslatitude", "lati"}
_LON_KEYS = {"lon", "lng", "long", "longitude", "londd", "londeg", "longdd", "longdeg", "x", "gpslongitude", "longi"}
_ELE_KEYS = {"ele", "elev", "elevation", "alt", "altitude", "z", "height", "elevationm", "altitudem"}
_EAST_KEYS = {"easting", "east", "e", "eastingm", "x", "xm"}
_NORTH_KEYS = {"northing", "north", "n", "northingm", "y", "ym"}
_ZONE_KEYS = {"zone", "utmzone", "utm"}


def projected_crs(text: str) -> int | None:
    """An EPSG code from "EPSG:32646", "32646", "46N", "UTM 46N", "46 S" or "zone 46 north"."""
    s = (text or "").strip().upper().replace("ZONE", "").replace("UTM", "").replace("NORTH", "N").replace("SOUTH", "S")
    if m := re.fullmatch(r"\s*(?:EPSG:)?\s*(\d{4,5})\s*", s):
        return int(m.group(1))
    if m := re.fullmatch(r"\s*(\d{1,2})\s*([NS])\s*", s):
        zone = int(m.group(1))
        if 1 <= zone <= 60:
            return (32600 if m.group(2) == "N" else 32700) + zone
    return None


def _decode_table(src: bytes) -> tuple[list[str], list[list[str]], str]:
    """Header and rows of a delimited text table, with the delimiter found among , ; tab and |."""
    text = decode_text(src)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return [], [], ","
    head = lines[0]
    counts = {d: head.count(d) for d in (",", ";", "\t", "|")}
    delim = max(counts, key=lambda d: counts[d]) if max(counts.values()) else ","
    rows = list(csv.reader(lines, delimiter=delim))
    return [c.strip() for c in rows[0]], rows[1:], delim


def parse_coordinate_csv(src: bytes, filename: str, close_ring: bool, crs: str | None = None) -> tuple[dict, list[str]]:
    header, rows, delim = _decode_table(src)
    keys = [_header_key(h) for h in header]
    col = lambda names: next((i for i, k in enumerate(keys) if k in names), -1)
    lat_i, lon_i, ele_i = col(_LAT_KEYS), col(_LON_KEYS), col(_ELE_KEYS)
    east_i, north_i, zone_i = col(_EAST_KEYS), col(_NORTH_KEYS), col(_ZONE_KEYS)
    cell = lambda r, i: r[i].strip() if 0 <= i < len(r) else ""
    warnings: list[str] = []
    # Eastings/northings: columns named so, or x/y holding values far beyond degrees.
    named_lat = lat_i >= 0 and keys[lat_i] != "y"
    projected = not named_lat and east_i >= 0 and north_i >= 0
    if projected and keys[east_i] == "x":
        sample = [_num_cell(cell(r, east_i), delim) for r in rows[:20]]
        projected = any(v is not None and abs(v) > 360 for v in sample)
        if not projected:
            lat_i, lon_i = north_i, east_i  # x/y in degrees
    pts: list[list[float]] = []
    bad = 0
    if projected:
        code = projected_crs(crs or "") or (projected_crs(cell(rows[0], zone_i)) if rows and zone_i >= 0 else None)
        if code is None:
            raise ValueError(f"{filename} has eastings and northings: give their coordinate system, a UTM zone such as 46N or an EPSG code such as 32646 "
                             "(in “Coordinate system of eastings/northings”), or add a zone column.")
        try:
            tr = Transformer.from_crs(code, 4326, always_xy=True)
        except Exception:
            raise ValueError(f"EPSG:{code} is not a coordinate system TerraX knows.") from None
        for r in rows:
            e, n = _num_cell(cell(r, east_i), delim), _num_cell(cell(r, north_i), delim)
            if e is None or n is None:
                bad += 1
                continue
            lon, lat = tr.transform(e, n)
            if not (math.isfinite(lat) and math.isfinite(lon) and abs(lat) <= 90):
                bad += 1
                continue
            z = _num_cell(cell(r, ele_i), delim) if ele_i >= 0 else None
            pts.append([lon, lat, z] if z is not None else [lon, lat])
        warnings.append(f"Eastings and northings were converted from EPSG:{code} ({tr.source_crs.name if tr.source_crs else 'projected'}) to WGS84 longitude/latitude.")
    else:
        if lat_i < 0 or lon_i < 0:
            raise ValueError(f'{filename} needs latitude and longitude columns (for example "lat" and "lon"), or easting and northing columns with their '
                             f'coordinate system. Found: {", ".join(header) or "no header"}.')
        for r in rows:
            lat, lon = parse_degrees(_dec(cell(r, lat_i), delim), "lat"), parse_degrees(_dec(cell(r, lon_i), delim), "lon")
            if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
                bad += 1
                continue
            z = _num_cell(cell(r, ele_i), delim) if ele_i >= 0 else None
            pts.append([lon, lat, z] if z is not None else [lon, lat])
    if not pts:
        raise ValueError(f"{filename} has no readable coordinates (decimal degrees such as 25.6712, degrees–minutes–seconds such as 25°40'12\"N, or eastings/northings).")
    kept = [pts[0]]
    for q in pts[1:]:
        if q[0] != kept[-1][0] or q[1] != kept[-1][1]:
            kept.append(q)
    if close_ring and len(kept) > 3 and kept[-1][:2] == kept[0][:2]:
        kept.pop()  # the file already repeats the first corner at the end
    repeats = len(pts) - len(kept)
    name = re.sub(r"\.[^.]+$", "", filename)
    geom: dict[str, Any]
    if close_ring and len(kept) >= 3:
        geom = {"type": "Polygon", "coordinates": [[*kept, kept[0]]]}
    elif len(kept) >= 2:
        geom = {"type": "LineString", "coordinates": kept}
        if close_ring:
            warnings.append(f"{filename} has only {len(kept)} distinct points, too few for a boundary, so it is measured as a line.")
    else:
        geom = {"type": "Point", "coordinates": kept[0]}
    if bad:
        warnings.append(f"{bad} row{'' if bad == 1 else 's'} without readable coordinates {'were' if bad != 1 else 'was'} skipped.")
    if repeats:
        warnings.append(f"{repeats} repeated point{'' if repeats == 1 else 's'} (the same position as the one before) {'were' if repeats != 1 else 'was'} dropped.")
    return {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": name}, "geometry": geom}]}, warnings


def _dec(s: str, delim: str) -> str:
    """A decimal comma becomes a point when the comma is not the delimiter (1,5 → 1.5)."""
    return s.replace(",", ".") if delim != "," else s


def _num_cell(s: str, delim: str) -> float | None:
    try:
        v = float(_dec(s, delim).replace(" ", ""))
    except ValueError:
        return None
    return v if math.isfinite(v) else None


_QUADRANT = re.compile(r"^\s*([NS])\s*(.+?)\s*([EW])\s*$", re.I)
_BEARING_KEYS = {"bearing", "azimuth", "az", "bearingdeg", "azimuthdeg", "wcb", "wholecirclebearing", "direction"}
_DIST_KEYS = {"distance", "dist", "length", "horizontaldistance", "hd", "distancem", "lengthm", "horizontaldistancem"}
#: Below this precision (misclosure ÷ perimeter worse than 1 : 100) a leg was almost certainly mistyped.
GROSS_MISCLOSURE = 1 / 100


def parse_bearing(s: str) -> float | None:
    """A bearing in degrees clockwise from north: whole-circle ("45.5", "45°30'", "45 30 00") or quadrant ("N 45°30' E", "S45W")."""
    s = (s or "").strip()
    q = _QUADRANT.match(s)
    if q:
        a = parse_degrees(q.group(2), "lat")
        if a is None or not 0 <= a <= 90:
            return None
        ns, ew = q.group(1).upper(), q.group(3).upper()
        return {("N", "E"): a, ("S", "E"): 180 - a, ("S", "W"): 180 + a, ("N", "W"): (360 - a) % 360}[(ns, ew)]
    if re.search(r"[NSEW]", s, re.I):
        return None
    a = parse_degrees(s, "lat")
    if a is None or not 0 <= a <= 360:
        return None
    return a % 360


def parse_start(text: str) -> tuple[float, float] | None:
    """A start point as (lon, lat) from "lat, lon" in decimal degrees or degrees–minutes–seconds."""
    parts = re.split(r"\s*[,;]\s*|\s{2,}", (text or "").strip())
    if len(parts) != 2:
        return None
    lat, lon = parse_degrees(parts[0], "lat"), parse_degrees(parts[1], "lon")
    if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
        return None
    return lon, lat


def is_traverse(src: bytes) -> bool:
    header, _, _ = _decode_table(src)
    keys = {_header_key(h) for h in header}
    return bool(keys & _BEARING_KEYS) and bool(keys & _DIST_KEYS)


def parse_traverse(src: bytes, filename: str, close: bool, start: str | None, declination: float | None) -> tuple[dict, list[str], dict]:
    """A bearing–distance traverse from a start point. Legs are laid out in a plane (an azimuthal equidistant projection centred on
    the start, true north up), so for parcel-sized traverses distances and bearings keep their surveyed values. A closed traverse
    reports its misclosure and precision (perimeter ÷ misclosure) and is adjusted by the Bowditch (compass) rule: each point moves
    against the misclosure in proportion to the distance surveyed up to it."""
    header, rows, delim = _decode_table(src)
    keys = [_header_key(h) for h in header]
    bi = next(i for i, k in enumerate(keys) if k in _BEARING_KEYS)
    di = next(i for i, k in enumerate(keys) if k in _DIST_KEYS)
    origin = parse_start(start or "")
    if origin is None:
        raise ValueError(f"{filename} is a bearing–distance traverse: give its start point as latitude, longitude (for example 25.6712, 94.1065) "
                         "in “Traverse start point”, so it can be placed on the map.")
    warnings: list[str] = []
    legs: list[tuple[float, float]] = []
    bad = 0
    for r in rows:
        b = parse_bearing(r[bi] if bi < len(r) else "")
        d = _num_cell(r[di] if di < len(r) else "", delim)
        if b is None or d is None or d <= 0:
            bad += 1
            continue
        legs.append(((b + declination) % 360 if declination is not None else b, d))
    if len(legs) < 2:
        raise ValueError(f"{filename} has fewer than two readable legs (bearing in degrees, or a quadrant bearing such as N 45°30' E, and a distance in metres).")
    if bad:
        warnings.append(f"{bad} row{'' if bad == 1 else 's'} without a readable bearing and distance {'were' if bad != 1 else 'was'} skipped.")
    if declination is not None:
        warnings.append(f"Bearings were treated as magnetic and turned to true north with the declination {abs(declination):g}° {'east' if declination >= 0 else 'west'} (true = magnetic + declination).")
    pts = [(0.0, 0.0)]
    for b, d in legs:
        e, n = pts[-1]
        pts.append((e + d * math.sin(math.radians(b)), n + d * math.cos(math.radians(b))))
    perimeter = sum(d for _, d in legs)
    closure: dict[str, Any] = {"legs": len(legs), "length": perimeter, "closed": close}
    if close:
        ee, en = pts[-1]
        if math.hypot(ee, en) < 1e-9:  # floating-point residue of an exact closure
            ee = en = 0.0
        mis = math.hypot(ee, en)
        closure.update({"misclosure": mis, "misclosureE": ee, "misclosureN": en, "misclosureBearing": math.degrees(math.atan2(ee, en)) % 360,
                        "precision": perimeter / mis if mis > 0 else None})
        cum = 0.0
        adjusted = [(0.0, 0.0)]
        for (_, d), (e, n) in zip(legs, pts[1:], strict=True):
            cum += d
            adjusted.append((e - ee * cum / perimeter, n - en * cum / perimeter))
        pts = adjusted[:-1]  # the last point is the start again
        if mis > perimeter * GROSS_MISCLOSURE:
            warnings.append(f"The traverse misses its start by {fmt(mis, 4)} m, 1 : {fmt(perimeter / mis, 3)} of its length: a bearing or distance was probably "
                            "mistyped (or a leg is missing). The Bowditch adjustment spreads the error over all legs and does not fix a blunder.")
    lon0, lat0 = origin
    inv = Transformer.from_crs(f"+proj=aeqd +lat_0={lat0} +lon_0={lon0} +datum=WGS84 +units=m", "EPSG:4326", always_xy=True)
    coords = [list(inv.transform(e, n)) for e, n in pts]
    name = re.sub(r"\.[^.]+$", "", filename)
    geom = {"type": "Polygon", "coordinates": [[*coords, coords[0]]]} if close and len(coords) >= 3 else {"type": "LineString", "coordinates": coords}
    return {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": name}, "geometry": geom}]}, warnings, closure


def parse_shapefile_zip(path: Path, filename: str) -> tuple[dict, list[str]]:
    import geopandas as gpd

    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except zipfile.BadZipFile:
        raise ValueError(f"{filename} is not a valid zip file.") from None
    need = [x for x in (".shp", ".shx", ".dbf") if not any(n.lower().endswith(x) for n in names)]
    if need:
        raise ValueError(f"{filename} is missing {', '.join(need)}. Zip the .shp, .shx, .dbf and .prj files of the shapefile together.")
    shp = next(n for n in names if n.lower().endswith(".shp"))
    try:
        gdf = gpd.read_file(f"zip://{path}!{shp}")
    except Exception as err:
        raise ValueError(f"{filename} could not be read as a shapefile: {err}") from None
    warnings = []
    if gdf.crs is None:
        warnings.append("The shapefile has no .prj file, so its coordinates were assumed to be WGS84 longitude/latitude.")
    else:
        gdf = gdf.to_crs(4326)
        warnings.append(f"Shapefile coordinates were reprojected from {gdf.crs.name if hasattr(gdf.crs, 'name') else 'its CRS'} to WGS84 using the .prj file.")
    return json.loads(gdf.to_json(drop_id=True, default=str)), warnings


#: The largest KML read out of a KMZ (bytes): a zip can hold far more than its own size.
MAX_KML = 200_000_000


def read_kmz(path: Path, filename: str) -> tuple[bytes, list[str]]:
    """The KML in a KMZ: doc.kml, or else the first one, as Google Earth does."""
    try:
        with zipfile.ZipFile(path) as z:
            kml = [i for i in z.infolist() if i.filename.lower().endswith(".kml")]
            if not kml:
                raise ValueError(f"{filename} has no KML inside.")
            main = next((i for i in kml if i.filename.lower() == "doc.kml"), kml[0])
            if main.file_size > MAX_KML:
                raise ValueError(f"The KML inside {filename} is larger than {MAX_KML // 1_000_000} MB.")
            more = [f"{filename} holds {len(kml)} KML files; only {main.filename} was read."] if len(kml) > 1 else []
            return z.read(main), more
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError):  # damaged, encrypted or packed in an unknown way
        raise ValueError(f"{filename} is not a readable KMZ file (a zipped KML). Export it again.") from None


def parse_geopackage(path: Path, filename: str) -> tuple[dict, list[str]]:
    """Every layer of a GeoPackage that has shapes, as WGS84."""
    import geopandas as gpd

    feats: list[dict] = []
    warnings: list[str] = []
    try:
        layers = gpd.list_layers(path)
        for name in layers["name"]:
            gdf = gpd.read_file(path, layer=name)
            if not isinstance(gdf, gpd.GeoDataFrame):  # a table without shapes
                continue
            if gdf.crs is None:
                warnings.append(f"Layer “{name}” has no coordinate system, so its coordinates were assumed to be WGS84 longitude/latitude.")
            elif gdf.crs.to_epsg() != 4326:
                warnings.append(f"Layer “{name}” was reprojected from {gdf.crs.name} to WGS84.")
                gdf = gdf.to_crs(4326)
            feats += json.loads(gdf.to_json(drop_id=True, default=str))["features"]
    except Exception as err:
        raise ValueError(f"{filename} could not be read as a GeoPackage: {err}") from None
    return {"type": "FeatureCollection", "features": feats}, warnings


def _excel_as_text(path: Path) -> bytes:
    """The first worksheet as tab-separated text, for the readers of delimited files."""
    out = io.StringIO()
    clean = lambda v: "" if v is None else re.sub(r"\s+", " ", str(v))
    csv.writer(out, delimiter="\t").writerows([[clean(v) for v in r] for r in excel_rows(path)[0] if any(v is not None for v in r)])
    return out.getvalue().encode()


def parse_survey_file(path: Path, filename: str, close_ring: bool, crs: str | None = None, start: str | None = None,
                      declination: float | None = None, traverse: dict | None = None) -> tuple[dict, str, list[str]]:
    """`traverse`, when given, receives the closure of a bearing–distance traverse."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    tables = ("csv", "txt", "tsv", "xlsx", "xlsm", "xls")
    src = _excel_as_text(path) if is_workbook(path) else b"" if ext in ("kmz", "gpkg", "zip") else path.read_bytes()
    warnings: list[str] = []
    if ext in ("geojson", "json"):
        try:
            j = json.loads(src)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError(f"{filename} is not valid JSON.") from None
        crs = ((j.get("crs") or {}).get("properties") or {}).get("name") if isinstance(j, dict) else None
        if crs and not re.search(r"4326|CRS84", crs, re.I):
            raise ValueError(f'{filename} declares CRS "{crs}". GeoJSON must be in WGS84 longitude/latitude (RFC 7946); re-export it as EPSG:4326.')
        t = j.get("type") if isinstance(j, dict) else None
        if t == "FeatureCollection":
            fc = j
        elif t == "Feature":
            fc = {"type": "FeatureCollection", "features": [j]}
        elif t:
            fc = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": j}]}
        else:
            raise ValueError(f"{filename} is JSON but not GeoJSON.")
        fmt_name = "GeoJSON"
    elif ext == "kml":
        fc, fmt_name = parse_kml(src, filename), "KML"
    elif ext == "kmz":
        src, warnings = read_kmz(path, filename)
        fc, fmt_name = parse_kml(src, filename), "KMZ"
    elif ext == "gpkg":
        fc, warnings = parse_geopackage(path, filename)
        fmt_name = "GeoPackage"
    elif ext == "gpx":
        fc, fmt_name = parse_gpx(src, filename), "GPX"
    elif ext in tables and is_traverse(src):
        fc, warnings, closure = parse_traverse(src, filename, close_ring, start, declination)
        if traverse is not None:
            traverse.update(closure)
        fmt_name = "Traverse (bearings and distances)"
    elif ext in tables:
        fc, warnings = parse_coordinate_csv(src, filename, close_ring, crs)
        fmt_name = "Excel" if ext.startswith("xls") else "CSV"
    elif ext == "zip":
        fc, warnings = parse_shapefile_zip(path, filename)
        fmt_name = "Shapefile"
    elif ext == "shp":
        raise ValueError("Upload the shapefile as a .zip containing the .shp, .shx, .dbf and .prj files together.")
    else:
        raise ValueError(f"“.{ext or '?'}” is not a supported survey format. Use GeoJSON, KML or KMZ, GPX, GeoPackage, CSV or Excel (lat/lon) or a zipped shapefile.")
    if not fc.get("features"):
        raise ValueError(f"{filename} contains no features.")
    return fc, fmt_name, warnings


# ── Measurement ──────────────────────────────────────────────────────────────


def _open_ring(r: list) -> list:
    return r[:-1] if len(r) > 1 and r[0][0] == r[-1][0] and r[0][1] == r[-1][1] else r


def _utm_label(lat: float, lon: float) -> str:
    zone = min(60, int((lon + 180) // 6) + 1)
    south = lat < 0
    tr = _utm_transformer(zone, south)
    e, n = tr.transform(lon, lat)
    return f"{zone}{'S' if south else 'N'} {round(e)} E {round(n)} N"


_UTM: dict = {}


def _utm_transformer(zone: int, south: bool) -> Transformer:
    key = (zone, south)
    if key not in _UTM:
        _UTM[key] = Transformer.from_crs(4326, (32700 if south else 32600) + zone, always_xy=True)
    return _UTM[key]


def _vertices(points: list) -> list[dict]:
    all_zero = all(len(q) >= 3 and q[2] == 0 for q in points)
    return [{"index": i + 1, "lat": p[1], "lon": p[0],
             "elevation": p[2] if len(p) >= 3 and math.isfinite(p[2]) and not all_zero else None, "utm": _utm_label(p[1], p[0])} for i, p in enumerate(points)]


def _legs(points: list, closed: bool) -> list[dict]:
    out = []
    n = len(points)
    for i in range(n if closed else n - 1):
        j = (i + 1) % n if closed else i + 1
        az, _, d = GEOD.inv(points[i][0], points[i][1], points[j][0], points[j][1])
        out.append({"from": i + 1, "to": j + 1, "distance": d, "bearing": az % 360})
    return out


def _elev_range(points: list) -> dict | None:
    e = [p[2] for p in points if len(p) >= 3 and math.isfinite(p[2])]
    if not e or all(v == 0 for v in e):  # all-zero altitudes are placeholders (e.g. KML clampToGround)
        return None
    return {"min": min(e), "max": max(e)}


def _centroid(points: list) -> list[float]:
    """Mean position of points, as [lat, lon]."""
    n = len(points) or 1
    return [sum(p[1] for p in points) / n, sum(p[0] for p in points) / n]


def _unwrap(points: list, lon0: float) -> list[tuple[float, float]]:
    """Longitudes within 180° of lon0, so a shape across the antimeridian stays in one piece."""
    return [(p[0] + 360 * round((lon0 - p[0]) / 360), p[1]) for p in points]


def _crosses_itself(rings: list[list]) -> bool:
    """True when a ring's edges cross (corners out of order): its signed area sum then cancels and means nothing."""
    from shapely.geometry import LinearRing

    lon0 = rings[0][0][0]
    lat_c, lon_c = _centroid(rings[0])
    fwd = Transformer.from_crs("EPSG:4326", f"+proj=laea +lat_0={lat_c} +lon_0={lon_c} +datum=WGS84 +units=m", always_xy=True)
    for r in rings:
        pts = [fwd.transform(x, y) for x, y in _unwrap(r, lon0)]
        if len(pts) >= 3 and not LinearRing(pts).is_simple:
            return True
    return False


def _shape_centroid(rings: list[list], line: bool = False) -> list[float]:
    """Centre of area of a polygon (with holes), or centre of length of a line, as [lat, lon].

    Computed in a Lambert azimuthal equal-area projection centred on the shape, so the result is the
    true area-weighted centre rather than the mean of the corners (which leans towards densely digitised sides)."""
    from shapely.geometry import LineString, Polygon

    lon0 = rings[0][0][0]
    rings = [_unwrap(r, lon0) for r in rings]
    lat_c, lon_c = _centroid(rings[0])
    fwd = Transformer.from_crs("EPSG:4326", f"+proj=laea +lat_0={lat_c} +lon_0={lon_c} +datum=WGS84 +units=m", always_xy=True)
    proj = [[fwd.transform(x, y) for x, y in r] for r in rings]
    shp = LineString(proj[0]) if line else Polygon(proj[0], proj[1:])
    if shp.is_empty or (not line and shp.area <= 0) or (line and shp.length <= 0):
        return [lat_c, (lon_c + 180) % 360 - 180]
    c = shp.centroid
    lon, lat = fwd.transform(c.x, c.y, direction="INVERSE")
    return [lat, (lon + 180) % 360 - 180]


METHOD = "geodesic on the WGS84 ellipsoid (Karney 2013)"


def _ring_area(ring: list) -> float:
    r = _open_ring(ring)
    area, _ = GEOD.polygon_area_perimeter([p[0] for p in r], [p[1] for p in r])
    return abs(area)


def measure_geometry(name: str, g: dict) -> list[dict]:
    t = g.get("type")
    raw = g.get("coordinates")
    c: list = raw if isinstance(raw, list) else []  # a geometry without coordinates measures as nothing
    if t == "Polygon":
        outer = _open_ring(c[0] if c else [])
        if len(outer) < 3:
            return []
        holes = [h for h in c[1:] if len(_open_ring(h)) >= 3]
        legs = _legs(outer, True)
        return [{"name": name, "kind": "Polygon", "area": max(0.0, _ring_area(outer) - sum(_ring_area(h) for h in holes)), "length": sum(l["distance"] for l in legs),
                 "vertices": _vertices(outer), "legs": legs, "centroid": _shape_centroid([outer] + [_open_ring(h) for h in holes]), "holes": len(holes), "method": METHOD, "elevation": _elev_range(outer),
                 "crossesItself": _crosses_itself([outer] + [_open_ring(h) for h in holes])}]
    if t == "MultiPolygon":
        return [x for i, p in enumerate(c) for x in measure_geometry(f"{name} (part {i + 1})", {"type": "Polygon", "coordinates": p})]
    if t == "LineString":
        if len(c) < 2:
            return []
        legs = _legs(c, False)
        return [{"name": name, "kind": "Line", "area": None, "length": sum(l["distance"] for l in legs), "vertices": _vertices(c), "legs": legs,
                 "centroid": _shape_centroid([c], line=True), "holes": 0, "method": METHOD, "elevation": _elev_range(c)}]
    if t == "MultiLineString":
        return [x for i, l in enumerate(c) for x in measure_geometry(f"{name} (part {i + 1})", {"type": "LineString", "coordinates": l})]
    if t in ("Point", "MultiPoint"):
        pts = [c] if t == "Point" else c
        if not pts or not all(isinstance(q, list) and len(q) >= 2 for q in pts):
            return []
        return [{"name": name, "kind": "Points", "area": None, "length": None, "vertices": _vertices(pts), "legs": [], "centroid": _centroid(pts), "holes": 0, "method": "point positions", "elevation": _elev_range(pts)}]
    if t == "GeometryCollection":
        return [x for i, sub in enumerate(g.get("geometries", [])) for x in measure_geometry(f"{name} ({i + 1})", sub)]
    return []


def measure_survey(filename: str, fmt_name: str, fc: dict, warnings: list[str]) -> dict:
    feats = []
    for i, f in enumerate(fc.get("features", [])):
        g = (f or {}).get("geometry")
        if not g:
            continue
        p = f.get("properties") or {}
        name = str(p.get("name") or p.get("Name") or p.get("NAME") or p.get("id") or f"Feature {i + 1}")
        # Guard projected coordinates before measuring them as degrees.
        _check_degrees(g, filename)
        feats += measure_geometry(name, g)
    if not feats:
        raise ValueError(f"{filename} has no measurable polygons, lines or points.")
    warnings = list(warnings)
    for f in feats:
        if f.get("crossesItself"):
            warnings.append(f"{f['name']}: the boundary crosses itself, so its corners are probably out of order and the area shown is not meaningful "
                            "(overlapping loops cancel or double-count). List the corners in order around the edge.")
    lats = [v["lat"] for f in feats for v in f["vertices"]]
    lons = [v["lon"] for f in feats for v in f["vertices"]]
    return {"filename": filename, "format": fmt_name, "features": feats, "geojson": fc, "bounds": [[min(lats), min(lons)], [max(lats), max(lons)]], "warnings": warnings}


def _check_degrees(g: dict, filename: str) -> None:
    pts: list = []

    def walk(c):
        if isinstance(c, (list, tuple)) and len(c) >= 2 and isinstance(c[0], (int, float)) and isinstance(c[1], (int, float)):
            pts.append(c)
        elif isinstance(c, (list, tuple)):
            for x in c:
                walk(x)

    def collect(geom: dict) -> None:
        walk(geom.get("coordinates", []))
        for sub in geom.get("geometries", []) or []:
            collect(sub)

    collect(g)
    if any(abs(c[0]) > 180 or abs(c[1]) > 90 for c in pts):
        if all(abs(c[0]) <= 90 and abs(c[1]) <= 180 for c in pts):
            raise ValueError(f"{filename} has latitudes beyond ±90°: latitude and longitude look swapped. GeoJSON lists longitude first, then latitude.")
        raise ValueError(f"{filename} has coordinates outside longitude/latitude ranges; it is probably in a projected CRS. Re-export it in WGS84 (EPSG:4326).")


def format_area_m2(m2: float) -> str:
    if m2 < 10_000:
        return f"{fmt(m2, 5)} m² ({fmt(m2 / 10_000, 4)} ha, {fmt(m2 / ACRE_M2, 4)} acres)"
    km = f", {fmt(m2 / 1e6, 4)} km²" if m2 >= 1e6 else ""
    return f"{fmt(m2 / 10_000, 5)} ha ({fmt(m2 / ACRE_M2, 5)} acres{km})"


def format_length(m: float) -> str:
    return f"{fmt(m / 1000, 5)} km" if m >= 1000 else f"{fmt(m, 5)} m"


def to_dms(deg: float, pos: str, neg: str) -> str:
    hemi = pos if deg >= 0 else neg
    a = abs(deg)
    d = math.floor(a)
    m = math.floor((a - d) * 60)
    s = round(((a - d) * 60 - m) * 60 * 100) / 100
    if s >= 60:
        s -= 60
        m += 1
    if m >= 60:
        m -= 60
        d += 1
    return f"{d}°{m:02d}′{s:05.2f}″ {hemi}"


def elevation_profile(f: dict, threshold: float = 5) -> dict | None:
    if f["kind"] != "Line" or len(f["vertices"]) < 2 or any(v["elevation"] is None for v in f["vertices"]):
        return None
    pts = [{"distance": 0.0, "elevation": f["vertices"][0]["elevation"]}]
    for i, leg in enumerate(f["legs"]):
        pts.append({"distance": pts[i]["distance"] + leg["distance"], "elevation": f["vertices"][i + 1]["elevation"]})
    gain_raw = loss_raw = gain = loss = 0.0
    ref = pts[0]["elevation"]
    for i in range(1, len(pts)):
        d = pts[i]["elevation"] - pts[i - 1]["elevation"]
        if d > 0:
            gain_raw += d
        else:
            loss_raw -= d
        e = pts[i]["elevation"]
        if e - ref >= threshold:
            gain += e - ref
            ref = e
        elif ref - e >= threshold:
            loss += ref - e
            ref = e
    return {"points": pts, "gainRaw": gain_raw, "lossRaw": loss_raw, "gain": gain, "loss": loss, "threshold": threshold}


def magnetic_bearing(true_bearing: float, declination: float) -> float:
    return ((true_bearing - declination) % 360 + 360) % 360


def near_text(p: dict) -> str:
    """"3.2 km NE of Kohima", or "at Kohima" within half a kilometre."""
    if p["distanceKm"] < 0.5 or not p.get("direction"):
        return f"at {p['name']}"
    return f"{fmt(p['distanceKm'], 3)} km {p['direction']} of {p['name']}"


def add_nearest_place(r: dict) -> None:
    """Names the nearest bundled place (Natural Earth populated places) for each feature's centre, so a boundary in the wrong place shows."""
    from ..services.place import nearest_places

    for f in r["features"]:
        lat, lon = f["centroid"]
        near = nearest_places(lat, lon, 1)
        f["near"] = near[0] if near else None


def traverse_markdown(c: dict) -> list[str]:
    lines = ["### Traverse closure", "", f"- {c['legs']} legs, {format_length(c['length'])} surveyed"]
    if c.get("closed") and "misclosure" in c:
        if c["precision"] is None:
            lines.append("- The traverse closes exactly on its start.")
        else:
            lines += [f"- Misclosure: {fmt(c['misclosure'], 4)} m towards {c['misclosureBearing']:.1f}° (ΔE {fmt(c['misclosureE'], 4)} m, ΔN {fmt(c['misclosureN'], 4)} m)",
                      f"- Precision: 1 : {fmt(c['precision'], 4)} (surveyed length ÷ misclosure; the precision required depends on the survey's purpose and local rules)",
                      "- Adjusted by the Bowditch (compass) rule: each point moved against the misclosure in proportion to the distance surveyed up to it."]
    lines += ["- Laid out from the start point in an azimuthal equidistant plane (true north), which keeps surveyed distances and bearings for parcel-sized traverses.", ""]
    return lines


def survey_markdown(r: dict, declination: float | None = None) -> str:
    n = len(r["features"])
    lines = ["## Dataset", "", f"- File: {r['filename']} ({r['format']}); {n} feature{'' if n == 1 else 's'}", "", "## Results", ""]
    if r.get("traverse"):
        lines += traverse_markdown(r["traverse"])
    any_profile = False
    for f in r["features"]:
        lines += [f"### {f['name']} ({f['kind'].lower()})", ""]
        if f["area"] is not None:
            holes = f" (after subtracting {f['holes']} hole{'' if f['holes'] == 1 else 's'})" if f["holes"] else ""
            lines.append(f"- Area: {format_area_m2(f['area'])}{holes}")
        if f["length"] is not None:
            lines.append(f"- {'Perimeter' if f['kind'] == 'Polygon' else 'Length'}: {format_length(f['length'])}")
        lines.append(f"- Vertices: {len(f['vertices'])}; centroid {to_dms(f['centroid'][0], 'N', 'S')}, {to_dms(f['centroid'][1], 'E', 'W')}")
        if f.get("near"):
            lines.append(f"- Location: {near_text(f['near'])}. If this is not where the land is, latitude and longitude may be swapped or the wrong coordinate system was chosen.")
        if f["elevation"]:
            lines.append(f"- Elevation range: {fmt(f['elevation']['min'])}–{fmt(f['elevation']['max'])} m (from the file)")
        lines += [f"- Method: {f['method']}", ""]
        prof = elevation_profile(f)
        if prof:
            any_profile = True
            lines += [f"- Elevation profile: ascent {fmt(prof['gain'])} m and descent {fmt(prof['loss'])} m counting changes over {prof['threshold']:g} m (all changes: +{fmt(prof['gainRaw'])} / −{fmt(prof['lossRaw'])} m)", ""]
        if f["legs"] and len(f["legs"]) <= 60:
            if declination is None:
                lines += ["| Leg | Distance | Bearing (true) |", "|---|---|---|", *[f"| {l['from']} → {l['to']} | {fmt(l['distance'], 5)} m | {l['bearing']:.1f}° |" for l in f["legs"]], ""]
            else:
                lines += ["| Leg | Distance | Bearing (true) | Bearing (magnetic) |", "|---|---|---|---|",
                          *[f"| {l['from']} → {l['to']} | {fmt(l['distance'], 5)} m | {l['bearing']:.1f}° | {magnetic_bearing(l['bearing'], declination):.1f}° |" for l in f["legs"]], ""]
    lines += ["## Method and limits", "",
              "- Areas, perimeters, distances and bearings are geodesic values on the WGS84 ellipsoid (Karney 2013, via PROJ), exact for features of any size.",
              "- Bearings are initial geodesic azimuths from true north; magnetic bearings differ by the local declination." if declination is None else
              (f"- Bearings are initial geodesic azimuths from true north. Magnetic bearings use the declination {abs(declination):.2f}° {'east' if declination >= 0 else 'west'} "
               f"from the {r['declination']['source']} for {r['declination']['date']} at {r['declination']['lat']:.4f}°, {r['declination']['lon']:.4f}°: magnetic = true − declination. "
               "Declination changes with place and year (by about a tenth of a degree a year in many places)." if r.get("declination") else
               f"- Bearings are initial geodesic azimuths from true north. Magnetic bearings use the declination entered by the user ({abs(declination):g}° {'east' if declination >= 0 else 'west'}): magnetic = true − declination. Declination changes with place and year; take it from a current geomagnetic model (for example the NOAA World Magnetic Model calculator).")]
    if any_profile:
        lines.append("- Elevations come from the file (GPS or a DEM in the source software). GPS heights are typically about 1.5–3 times less precise than horizontal positions, and that noise inflates a summed ascent, so a 5 m threshold is also shown.")
    lines.append("- Accuracy is limited by the input coordinates: consumer GPS is typically 3–10 m, so small plots can carry large relative area errors.")
    lines += [f"- {w}" for w in r["warnings"]]
    return "\n".join(lines)


def boundary_from_survey(r: dict) -> dict | None:
    """The polygons of a survey as an analysis boundary (name, WGS84 GeoJSON, area)."""
    polys = [f for f in r["geojson"]["features"] if (f.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon")]
    if not polys:
        return None
    area = sum(f["area"] for f in r["features"] if f["kind"] == "Polygon" and f["area"])
    return {"name": r["filename"], "geojson": {"type": "FeatureCollection", "features": polys}, "areaM2": area}
