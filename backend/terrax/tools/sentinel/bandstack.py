"""One analysis-ready GeoTIFF from a raw Sentinel-2 L2A or Landsat Collection 2 Level-2 download.

The input is the product as the agencies deliver it (a Sentinel-2 .SAFE .zip, a Landsat .tar) or its band files uploaded
one by one. The output matches TerraX's own downloads (services.live): float32 surface reflectance with NaN for no
data in the order blue, green, red, NIR, then SWIR1 and SWIR2 when both are given, then the scene's quality band
(Sentinel-2 SCL or Landsat QA_PIXEL) when given.

* Sentinel-2 L2A: reflectance = (DN + BOA_ADD_OFFSET) / 10,000, with BOA_ADD_OFFSET read per band from MTD_MSIL2A.xml
  (General_Info/Product_Image_Characteristics/BOA_ADD_OFFSET_VALUES_LIST, band_id 0 = B01 … 7 = B08, 8 = B8A,
  11 = B11, 12 = B12; −1000 since processing baseline 04.00 of January 2022, absent before). DN 0 is no data. The 20 m
  bands (B11, B12, SCL) are put on the 10 m grid by nearest neighbour, which keeps their values (each 20 m pixel
  becomes four 10 m pixels).
* Landsat Collection 2 Level-2 (USGS LSDS-1618 for Landsat 4–7, LSDS-1619 for 8–9): reflectance = DN × 0.0000275 − 0.2;
  DN 0 is fill. Bands B2–B7 on Landsat 8–9 (OLI), B1–B5 and B7 on Landsat 4, 5 and 7 (TM, ETM+).
"""

from __future__ import annotations

import re
import tarfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ...processing.indices import LANDSAT_C2_L2

ROLES = ["blue", "green", "red", "nir", "swir1", "swir2"]
S2_BANDS = {"B02": "blue", "B03": "green", "B04": "red", "B08": "nir", "B11": "swir1", "B12": "swir2"}
S2_BAND_ID = {"B02": "1", "B03": "2", "B04": "3", "B08": "7", "B11": "11", "B12": "12"}  # band_id in MTD_MSIL2A.xml
LANDSAT_BANDS = {"oli": {"SR_B2": "blue", "SR_B3": "green", "SR_B4": "red", "SR_B5": "nir", "SR_B6": "swir1", "SR_B7": "swir2"},
                 "tm": {"SR_B1": "blue", "SR_B2": "green", "SR_B3": "red", "SR_B4": "nir", "SR_B5": "swir1", "SR_B7": "swir2"}}

_S2 = re.compile(r"_(B0[2348]|B1[12]|SCL)_(10|20|60)m\.(jp2|tiff?)$", re.I)
_S2_TILE_DATE = re.compile(r"(T\d{2}[A-Z]{3})_(\d{8})T\d{6}_", re.I)
_LANDSAT = re.compile(r"^(L[COTE](0[4-9])_L2S[PR]_\d{6}_\d{8}_\d{8}_\d{2}_T[12RT])_(SR_B\d|QA_PIXEL)\.tiff?$", re.I)
_LANDSAT_L1 = re.compile(r"^L[COTE]0\d_L1(TP|GT|GS)_", re.I)
_MTD = re.compile(r"MTD_MSIL2A\.xml$", re.I)
ARCHIVE = (".zip", ".tar", ".tar.gz", ".tgz")
BLOCK_ROWS = 1024  # Sentinel-2 JP2 files are tiled 1024 × 1024 internally
TIFF_ROWS = 256  # other sources: smaller strips, less memory
MAX_SIDE = 20_000  # pixels; guards memory against a file that declares a huge size
CACHE_BYTES = 32 << 20  # GDAL's block cache (rasterio takes bytes) otherwise takes 5 % of the machine's memory


class StackError(ValueError):
    """The files are not a product TerraX can stack; the message says why and what to upload."""


@dataclass
class Member:
    """One file of the product: its base name, a path GDAL can open (inside an archive or not), and its archive."""

    name: str
    gdal: str
    archive: Path | None = None
    inner: str | None = None

    def read_bytes(self) -> bytes:
        if self.archive is None:
            return Path(self.gdal).read_bytes()
        assert self.inner is not None
        if self.archive.name.lower().endswith(".zip"):
            with zipfile.ZipFile(self.archive) as z:
                return z.read(self.inner)
        with tarfile.open(self.archive) as t:
            f = t.extractfile(self.inner)
            if f is None:
                raise StackError(f"{self.name} in {self.archive.name} could not be read.")
            return f.read()


@dataclass
class Plan:
    mission: str  # "s2" or "landsat"
    label: str  # for the output name and the notes
    bands: dict[str, Member]  # role → file
    qa: Member | None
    scale: float
    offsets: dict[str, float] = field(default_factory=dict)  # role → additive offset in reflectance
    notes: list[str] = field(default_factory=list)


def members(files: list[tuple[str, Path]]) -> list[Member]:
    """Every file uploaded, and every file inside uploaded .zip and .tar archives."""
    out: list[Member] = []
    for name, path in files:
        low = name.lower()
        if low.endswith(".zip"):
            try:
                with zipfile.ZipFile(path) as z:
                    inner = [n for n in z.namelist() if not n.endswith("/")]
            except zipfile.BadZipFile:
                raise StackError(f"{name} is not a valid zip archive.") from None
            out += [Member(n.rsplit("/", 1)[-1], f"/vsizip/{path}/{n}", path, n) for n in inner]
        elif low.endswith(ARCHIVE):
            try:
                with tarfile.open(path) as t:
                    inner = [m.name for m in t.getmembers() if m.isfile()]
            except tarfile.TarError:
                raise StackError(f"{name} is not a valid tar archive.") from None
            out += [Member(n.rsplit("/", 1)[-1], f"/vsitar/{path}/{n}", path, n) for n in inner]
        else:
            out.append(Member(name, str(path)))
    return out


def plan(files: list[Member]) -> Plan:
    names = [m.name for m in files]
    if any("MSIL1C" in n.upper() for n in names) or any(_LANDSAT_L1.match(n) for n in names):
        raise StackError("These are Level-1 files (top-of-atmosphere). Upload the Level-2 product instead: Sentinel-2 L2A or Landsat Collection 2 Level-2, "
                         "which hold surface reflectance.")
    s2 = [m for m in files if _S2.search(m.name)]
    ls = [m for m in files if _LANDSAT.match(m.name)]
    if s2 and ls:
        raise StackError("The files mix Sentinel-2 and Landsat. Stack one scene at a time.")
    if s2:
        return _plan_s2(files, s2)
    if ls:
        return _plan_landsat(ls)
    raise StackError("No Sentinel-2 L2A or Landsat Collection 2 Level-2 band files were found. Upload the product as downloaded (a Sentinel-2 .SAFE .zip or a "
                     "Landsat .tar), or its band files with their original names (for example T43QGU_20240105T052139_B04_10m.jp2 or "
                     "LC09_L2SP_137042_20240110_20240111_02_T1_SR_B4.TIF).")


def _one_scene(keys: set[str], what: str) -> None:
    if len(keys) > 1:
        raise StackError(f"The files come from {len(keys)} {what} ({', '.join(sorted(keys))}). Stack one scene at a time.")


def _plan_s2(files: list[Member], s2: list[Member]) -> Plan:
    scenes = {m.group(1).upper() + " " + m.group(2) for f in s2 if (m := _S2_TILE_DATE.search(f.name))}
    _one_scene(scenes, "tiles or dates")
    best: dict[str, tuple[int, Member]] = {}  # band → (resolution, file); the finest resolution of each band wins
    for f in s2:
        m = _S2.search(f.name)
        assert m is not None
        band, res = m.group(1).upper(), int(m.group(2))
        if band not in best or res < best[band][0]:
            best[band] = (res, f)
    bands = {S2_BANDS[b]: f for b, (_, f) in best.items() if b in S2_BANDS}
    qa = best["SCL"][1] if "SCL" in best else None
    label = "S2_L2A_" + (next(iter(scenes)).replace(" ", "_") if scenes else "scene")
    p = Plan("s2", label, bands, qa, 1e-4)
    mtd = [f for f in files if _MTD.search(f.name)]
    if mtd:
        offsets = _s2_offsets(mtd[0].read_bytes())
        p.offsets = {S2_BANDS[b]: offsets.get(S2_BAND_ID[b], 0) * 1e-4 for b in S2_BANDS}
        p.notes.append("Reflectance = (DN + BOA_ADD_OFFSET) / 10,000 with the offsets in MTD_MSIL2A.xml (" + ", ".join(sorted({f"{v:g}" for v in offsets.values()})) + ")."
                        if offsets else "Reflectance = DN / 10,000: MTD_MSIL2A.xml lists no BOA_ADD_OFFSET (processing baseline before 04.00).")
    _require(p)
    return p


def _s2_offsets(xml: bytes) -> dict[str, float]:
    """band_id → BOA_ADD_OFFSET from MTD_MSIL2A.xml (empty before processing baseline 04.00)."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise StackError("MTD_MSIL2A.xml could not be read as XML.") from None
    return {e.attrib["band_id"]: float(e.text or 0) for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "BOA_ADD_OFFSET" and "band_id" in e.attrib}


def _plan_landsat(ls: list[Member]) -> Plan:
    matches = [(_LANDSAT.match(f.name), f) for f in ls]
    _one_scene({m.group(1).upper() for m, _ in matches if m}, "scenes")
    first = matches[0][0]
    assert first is not None
    sensor = "oli" if first.group(2) in ("08", "09") else "tm"
    table = LANDSAT_BANDS[sensor]
    bands: dict[str, Member] = {}
    qa = None
    for m, f in matches:
        assert m is not None
        key = m.group(3).upper()
        if key == "QA_PIXEL":
            qa = f
        elif key in table:
            bands[table[key]] = f
    scale, offset = LANDSAT_C2_L2
    p = Plan("landsat", first.group(1).upper(), bands, qa, scale, dict.fromkeys(ROLES, offset))
    p.notes.append(f"Reflectance = DN × {scale:g} − {abs(offset):g} (USGS Landsat Collection 2 Level-2 scale factor and offset); DN 0 is fill.")
    _require(p)
    return p


def _require(p: Plan) -> None:
    missing = [r for r in ROLES[:4] if r not in p.bands]
    if missing:
        names = ({"blue": "B02", "green": "B03", "red": "B04", "nir": "B08"} if p.mission == "s2"
                 else {r: k for k, r in LANDSAT_BANDS["oli" if p.label[2:4] in ("08", "09") else "tm"].items()})
        raise StackError(f"The blue, green, red and NIR bands are all needed; missing: {', '.join(f'{r} ({names[r]})' for r in missing)}.")
    swir = [r for r in ("swir1", "swir2") if r in p.bands]
    if len(swir) == 1:
        del p.bands[swir[0]]
        p.notes.append(f"Only {swir[0].upper()} was given, so it was left out: SWIR bands are stacked as a pair (bands 5 and 6).")


def build(p: Plan, out: Path, progress=None) -> dict:
    """Writes the stack and returns its band names, the band roles and quality-band settings, and notes."""
    import rasterio

    with rasterio.Env(GDAL_CACHEMAX=CACHE_BYTES):
        return _build(p, out, progress)


def _build(p: Plan, out: Path, progress) -> dict:
    import rasterio
    import rasterio.errors
    from rasterio.enums import Resampling
    from rasterio.windows import Window

    roles = [r for r in ROLES if r in p.bands]
    sources = [p.bands[r] for r in roles] + ([p.qa] if p.qa else [])
    try:
        with rasterio.open(p.bands["red"].gdal) as ref:
            crs, transform, w, h = ref.crs, ref.transform, ref.width, ref.height
        if max(w, h) > MAX_SIDE:
            raise StackError(f"{p.bands['red'].name} is {w} × {h} pixels; whole scenes are at most about 11,000 pixels a side (a Sentinel-2 tile at 10 m).")
        for s in sources:
            with rasterio.open(s.gdal) as ds:
                if ds.crs != crs or not np.allclose([ds.bounds.left, ds.bounds.top], [transform.c, transform.f], atol=abs(transform.a)):
                    raise StackError(f"{s.name} does not cover the same area as {p.bands['red'].name}. Stack the bands of one scene.")
        if p.mission == "s2" and not p.offsets:
            p.offsets, note = _s2_offset_from_data(p.bands["blue"].gdal, p.qa.gdal if p.qa else None)
            p.notes.append(note)
        names = [f"{r} ({_band_code(s.name)})" for r, s in zip(roles, sources[: len(roles)], strict=True)] + (["scl" if p.mission == "s2" else "qa_pixel"] if p.qa else [])
        profile = {"driver": "GTiff", "width": w, "height": h, "count": len(sources), "dtype": "float32", "crs": crs, "transform": transform,
                   "nodata": np.nan, "compress": "deflate", "predictor": 3, "tiled": True, "blockxsize": 512, "blockysize": 512, "BIGTIFF": "IF_SAFER",
                   "num_threads": "ALL_CPUS", "interleave": "band"}
        # Band by band (each band is stored apart), in strips, one source file open at a time: little memory, each source tile decoded once.
        with rasterio.open(out, "w", **profile) as dst:
            for i, s in enumerate(sources):
                with rasterio.open(s.gdal) as ds:
                    sy = ds.height / h
                    step = BLOCK_ROWS if s.name.lower().endswith(".jp2") else TIFF_ROWS
                    for r0 in range(0, h, step):
                        rows = min(step, h - r0)
                        band = ds.read(1, window=Window(0, r0 * sy, ds.width, rows * sy), out_shape=(rows, w), resampling=Resampling.nearest).astype(np.float32)
                        fill = band == 0
                        if i < len(roles):  # in place: the strip is the only large array in memory
                            band *= np.float32(p.scale)
                            band += np.float32(p.offsets.get(roles[i], 0.0))
                        if i < len(roles) or p.mission == "s2":  # SCL 0 is no data; QA_PIXEL keeps its fill bit for the cloud mask
                            band[fill] = np.nan
                        dst.write(band, i + 1, window=Window(0, r0, w, rows))
                        if progress:
                            progress((i * h + r0 + rows) / (len(sources) * h))
            for i, n in enumerate(names, start=1):
                dst.set_band_description(i, n)
    except rasterio.errors.RasterioIOError as err:
        raise StackError(f"A band file could not be read ({err}).") from None
    res = abs(transform.a)
    p.notes.append(f"{'Sentinel-2 L2A' if p.mission == 's2' else 'Landsat Collection 2 Level-2'} {p.label}: {', '.join(names)} on a {res:g} m grid"
                   + (" (20 m bands put on the 10 m grid by nearest neighbour)." if p.mission == "s2" and any(_band_code(s.name) in ("B11", "B12", "SCL") for s in sources) else "."))
    qa = {"band": len(roles), "kind": "scl" if p.mission == "s2" else "landsat"} if p.qa else None
    return {"names": names, "bands": {r: i for i, r in enumerate(roles)}, "qa": qa, "notes": p.notes}


def _band_code(name: str) -> str:
    m = _S2.search(name) or _LANDSAT.match(name)
    if m is None:
        return name
    return m.group(1).upper() if _S2.search(name) else m.group(3).upper().removeprefix("SR_")


def _s2_offset_from_data(blue_path: str, scl_path: str | None) -> tuple[dict[str, float], str]:
    """Without MTD_MSIL2A.xml: whether the numbers carry ESA's offset, from blue over vegetation (services.live.offset_in_data)."""
    import rasterio
    from rasterio.enums import Resampling

    from ...services.live import offset_in_data

    if scl_path is None:
        raise StackError("Add MTD_MSIL2A.xml (in the .SAFE folder) or the SCL band: one of them is needed to tell whether the numbers carry the −1000 "
                         "offset of processing baseline 04.00 (January 2022).")
    with rasterio.open(blue_path) as blue, rasterio.open(scl_path) as scl:
        k = max(1, max(blue.width, blue.height) // 1024)
        shape = (max(1, blue.height // k), max(1, blue.width // k))
        b = blue.read(1, out_shape=shape, resampling=Resampling.nearest).astype(np.float32)
        s = scl.read(1, out_shape=shape, resampling=Resampling.nearest).astype(np.float32)
    in_data = offset_in_data(b, s)
    if in_data is None:
        raise StackError("Add MTD_MSIL2A.xml (in the .SAFE folder): the scene has too little vegetation to tell from the data whether the numbers carry "
                         "the −1000 offset of processing baseline 04.00 (January 2022).")
    if in_data:
        return dict.fromkeys(ROLES, -0.1), ("Reflectance = (DN − 1000) / 10,000: without MTD_MSIL2A.xml, the blue numbers over vegetation (above 1000) show the "
                                            "offset of processing baseline 04.00.")
    return {}, "Reflectance = DN / 10,000: without MTD_MSIL2A.xml, the blue numbers over vegetation (below 1000) show no offset."
