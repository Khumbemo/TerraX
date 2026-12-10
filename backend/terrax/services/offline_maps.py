"""Offline world imagery: NASA Blue Marble Next Generation, downloaded once from NASA GIBS and served by TerraX.

The layer, its deepest zoom level, picture format, date and tile address are read from GIBS's own WMTS capabilities
document (nothing is assumed about them), then every tile from zoom 0 to that level is fetched, a few at a time, into
one MBTiles file (SQLite; QGIS opens it too) in the storage folder. An interrupted download resumes where it stopped.
Blue Marble is public domain (NASA Visible Earth).
"""

from __future__ import annotations

import sqlite3
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import settings

CAPABILITIES_URL = "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/wmts.cgi?SERVICE=WMTS&REQUEST=GetCapabilities"
LAYER = "BlueMarble_NextGeneration"
NAME = "bluemarble"
WORKERS = 4  # tiles fetched at once: gentle on NASA's free service
BATCH = 256  # tiles saved together
RETRIES = 3
RETRY_PAUSE_S = 1.0  # doubled after each failed try of a tile
_NS = {"w": "http://www.opengis.net/wmts/1.0", "ows": "http://www.opengis.net/ows/1.1"}
_MEDIA = {"image/jpeg": "jpg", "image/png": "png"}


class OfflineMapError(RuntimeError):
    """The download could not start or finish; the message says why."""


@dataclass(frozen=True)
class Layer:
    """What GIBS says about a layer: enough to fetch every tile."""

    identifier: str
    template: str  # with {TileMatrix}, {TileRow}, {TileCol} (and {Time}, {TileMatrixSet} filled in)
    maxzoom: int
    extension: str

    def url(self, z: int, x: int, y: int) -> str:
        return self.template.replace("{TileMatrix}", str(z)).replace("{TileRow}", str(y)).replace("{TileCol}", str(x))


def parse_capabilities(xml: bytes, identifier: str = LAYER) -> Layer:
    """The layer's tile address, deepest Web Mercator level and format, from a WMTS capabilities document."""
    root = ET.fromstring(xml)
    for layer in root.iter(f"{{{_NS['w']}}}Layer"):
        if layer.findtext("ows:Identifier", namespaces=_NS) != identifier:
            continue
        sets = [s.text or "" for s in layer.iterfind("w:TileMatrixSetLink/w:TileMatrixSet", _NS)]
        levels = [int(s.rsplit("_Level", 1)[1]) for s in sets if s.startswith("GoogleMapsCompatible_Level") and s.rsplit("_Level", 1)[1].isdigit()]
        if not levels:
            raise OfflineMapError(f"NASA lists {identifier} without a Web Mercator tile set.")
        tile_set = f"GoogleMapsCompatible_Level{max(levels)}"
        resources = [(r.get("format") or "", r.get("template") or "") for r in layer.iterfind("w:ResourceURL", _NS) if r.get("resourceType") == "tile"]
        resource = next(((f, t) for f, t in resources if f in _MEDIA and t), None)
        if resource is None:
            raise OfflineMapError(f"NASA lists {identifier} without a JPEG or PNG tile address.")
        time_default = next((d.findtext("w:Default", namespaces=_NS) or "default" for d in layer.iterfind("w:Dimension", _NS)
                             if (d.findtext("ows:Identifier", namespaces=_NS) or "").lower() == "time"), "default")
        template = resource[1].replace("{TileMatrixSet}", tile_set).replace("{Time}", time_default)
        return Layer(identifier, template, max(levels), _MEDIA[resource[0]])
    near = sorted({i.text or "" for i in root.iterfind(".//w:Layer/ows:Identifier", _NS) if "marble" in (i.text or "").lower()})
    raise OfflineMapError(f"NASA no longer lists {identifier}." + (f" Similar layers: {', '.join(near)}." if near else ""))


def tiles(maxzoom: int) -> Iterator[tuple[int, int, int]]:
    for z in range(maxzoom + 1):
        for x in range(2**z):
            for y in range(2**z):
                yield z, x, y


def total_tiles(maxzoom: int) -> int:
    return sum(4**z for z in range(maxzoom + 1))


def path(name: str = NAME) -> Path:
    return settings().storage_dir / "maps" / f"{name}.mbtiles"


def _open(p: Path) -> sqlite3.Connection:
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, check_same_thread=False, timeout=30)  # reads wait for a batch being written
    con.execute("CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY, value TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS tile_index ON tiles (zoom_level, tile_column, tile_row)")
    return con


def _meta(con: sqlite3.Connection) -> dict[str, str]:
    return dict(con.execute("SELECT name, value FROM metadata").fetchall())


# ── The download ─────────────────────────────────────────────────────────────

_lock = threading.Lock()
_job: dict[str, Any] = {"state": "idle"}


def status(name: str = NAME) -> dict[str, Any]:
    """'missing', 'downloading' (with progress), 'incomplete' (stopped part-way: start again to resume), 'ready' or 'error'."""
    with _lock:
        job = dict(_job)
    p = path(name)
    if job.get("state") == "downloading":
        return job
    if not p.is_file():
        return {"state": "error", "error": job["error"]} if job.get("state") == "error" else {"state": "missing"}
    con = _open(p)
    try:
        meta = _meta(con)
        have = con.execute("SELECT COUNT(*) FROM tiles").fetchone()[0]
    finally:
        con.close()
    maxzoom = int(meta.get("maxzoom", 0))
    out: dict[str, Any] = {"state": "ready" if meta.get("complete") == "true" else "incomplete", "done": have, "total": total_tiles(maxzoom),
                           "bytes": p.stat().st_size, "maxzoom": maxzoom, "format": meta.get("format", "jpg")}
    if job.get("state") == "error":
        out["error"] = job["error"]
    return out


def start(fetch: Callable[[str], bytes] | None = None) -> dict[str, Any]:
    """Starts (or resumes) the download in a background thread; returns the status at once."""
    with _lock:
        if _job.get("state") == "downloading":
            return dict(_job)
        _job.clear()
        _job.update(state="downloading", done=0, total=0, bytes=0, phase="Reading NASA's list of layers")
    threading.Thread(target=_run, args=(fetch or _http_get,), name="offline-bluemarble", daemon=True).start()
    return status()


def _http_get(url: str) -> bytes:
    import httpx

    from .live import USER_AGENT

    r = httpx.get(url, timeout=60, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    r.raise_for_status()
    return r.content


def _fetch_tile(fetch: Callable[[str], bytes], url: str) -> bytes:
    for attempt in range(RETRIES):
        try:
            return fetch(url)
        except Exception:
            if attempt == RETRIES - 1:
                raise
            time.sleep(RETRY_PAUSE_S * 2**attempt)
    raise AssertionError("unreachable")


def _run(fetch: Callable[[str], bytes]) -> None:
    try:
        layer = parse_capabilities(fetch(CAPABILITIES_URL))
        p = path()
        con = _open(p)
        try:
            meta = {"name": "NASA Blue Marble Next Generation", "format": layer.extension, "minzoom": "0", "maxzoom": str(layer.maxzoom),
                    "bounds": "-180,-85.0511,180,85.0511", "type": "baselayer", "source": layer.template, "complete": "false",
                    "attribution": "Imagery: NASA Visible Earth, Blue Marble Next Generation, via NASA GIBS (public domain)"}
            con.executemany("INSERT OR REPLACE INTO metadata (name, value) VALUES (?, ?)", meta.items())
            con.commit()
            have = {(z, x, (2**z - 1) - r) for z, x, r in con.execute("SELECT zoom_level, tile_column, tile_row FROM tiles")}
            todo = [t for t in tiles(layer.maxzoom) if t not in have]
            with _lock:
                _job.update(phase="Downloading", done=len(have), total=total_tiles(layer.maxzoom), maxzoom=layer.maxzoom)
            with ThreadPoolExecutor(WORKERS) as pool:
                # In batches, so that a failure stops the download instead of leaving thousands of requests queued.
                for i in range(0, len(todo), BATCH):
                    batch = todo[i : i + BATCH]
                    for (z, x, y), data in zip(batch, pool.map(lambda t: _fetch_tile(fetch, layer.url(*t)), batch), strict=True):
                        con.execute("INSERT OR REPLACE INTO tiles VALUES (?, ?, ?, ?)", (z, x, (2**z - 1) - y, data))
                        with _lock:
                            _job["done"] += 1
                            _job["bytes"] += len(data)
                    con.commit()
            con.execute("INSERT OR REPLACE INTO metadata (name, value) VALUES ('complete', 'true')")
            con.commit()
        finally:
            con.close()
        with _lock:
            _job.clear()
            _job["state"] = "idle"
    except Exception as err:  # reported in the status; a new start resumes
        with _lock:
            _job.clear()
            _job.update(state="error", error=f"The download stopped: {err}. Start it again to continue where it stopped.")


def tile(z: int, x: int, y: int, name: str = NAME) -> tuple[bytes, str] | None:
    """One tile (XYZ numbering) and its media type, or None if it is not in the file. Deeper than the file goes, the
    part of its deepest tile that covers this one is enlarged, so the map never goes blank whatever level NASA offers."""
    p = path(name)
    if not p.is_file():
        return None
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=30)
    try:
        meta = _meta(con)
        deepest = int(meta.get("maxzoom", z))
        dz = max(0, z - deepest)
        row = con.execute("SELECT tile_data FROM tiles WHERE zoom_level = ? AND tile_column = ? AND tile_row = ?",
                          (z - dz, x >> dz, (2 ** (z - dz) - 1) - (y >> dz))).fetchone()
    finally:
        con.close()
    if row is None:
        return None
    media = "image/png" if meta.get("format") == "png" else "image/jpeg"
    if dz == 0:
        return bytes(row[0]), media
    return _enlarge(bytes(row[0]), dz, x, y, media), media


def _enlarge(data: bytes, dz: int, x: int, y: int, media: str) -> bytes:
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        n = 2**dz
        size = im.width // n
        left, top = (x % n) * size, (y % n) * size
        out = im.crop((left, top, left + size, top + size)).resize((im.width, im.height), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        out.save(buf, "PNG" if media == "image/png" else "JPEG", quality=90)
        return buf.getvalue()
