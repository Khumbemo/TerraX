"""Ordinary RGB photos (JPG/PNG/WebP/HEIC) from satellites, drones, aircraft or the ISS.

There is no georeferencing or calibrated reflectance, so only visible-band
indices are possible:

* VARI = (G − R) / (G + R − B)  (Gitelson et al. 2002)
* ExG = 2g − r − b on chromatic coordinates r = R/(R+G+B) …  (Woebbecke et al. 1995)

Vegetation cover is estimated by Otsu (1979) thresholding of ExG. EXIF camera,
time and GPS are read with Pillow (EXIF 2.3 / CIPA DC-008 tags).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from ...processing.photos import open_photo
from ...processing.report import format_bytes
from ...processing.stats import fmt, summarize

MAX_SIDE = 1024

#: Class separation D = (mean above − mean below the threshold) / pooled within-class SD, which unlike Otsu's η does not
#: fall when one class is small. Two equal normal classes 2 SD apart, the point below which their mixture has a single
#: peak, split at the midpoint give D = 2.919 (computed); one normal class split at its mean gives 2.647. A TerraX rule:
#: below this value the photo shows no clearer two-class structure than that boundary case.
SEPARATION_MIN = 2.919


def split_quality(values: np.ndarray, thr: float) -> dict:
    """Class means of ExG and their separation D for the split at ``thr`` (pixels above it are vegetation)."""
    lo, hi = values[values <= thr].astype(np.float64), values[values > thr].astype(np.float64)
    out = {"separation": None, "lowerMean": float(lo.mean()) if lo.size else None, "upperMean": float(hi.mean()) if hi.size else None}
    if lo.size and hi.size:
        within = (lo.size * lo.var() + hi.size * hi.var()) / values.size
        if within > 0:
            out["separation"] = float((hi.mean() - lo.mean()) / np.sqrt(within))
    return out


def cover_warning(values: np.ndarray, otsu_thr: float, q: dict) -> str | None:
    """Explain when ExG + Otsu cannot be trusted: Otsu always splits a photo in two, even one with a single cover type."""
    if not float(values.max()) > float(values.min()):
        return "Warning: every pixel has the same colour index, so there is nothing to split. The cover figure is not meaningful; check the photo by eye."
    if otsu_thr < 0:
        return (f"Warning: the photo shows no clear green class. Otsu put the split at ExG {otsu_thr:.3f}, below neutral grey (0), so it was raised to 0 "
                "and the cover counts pixels only slightly greener than grey. If the photo is bare ground, roads or roofs, the true cover is near 0 %.")
    lower, upper = q["lowerMean"], q["upperMean"]
    if lower is not None and upper is not None and lower > upper / 2:
        return (f"Warning: the pixels below the threshold (mean ExG {lower:.3f}) are closer in colour to the vegetation class ({upper:.3f}) than to neutral "
                "grey (0). The photo may be all vegetation, split into lighter and darker leaves; if so, the true cover is near 100 %.")
    if q["separation"] is not None and q["separation"] < SEPARATION_MIN:
        return (f"Warning: the colour index has no clear two-class structure (class separation {q['separation']:.2f} within-class SDs, below "
                f"{SEPARATION_MIN}). The photo may hold a single cover type; Otsu splits it anyway, so the cover figure may be far from the truth.")
    return None


def otsu(values: np.ndarray, bins: int = 256) -> float:
    lo, hi = float(values.min()), float(values.max())
    if not hi > lo:
        return hi
    w = (hi - lo) / bins
    idx = np.minimum(bins - 1, np.floor((values - lo) / w).astype(int))
    hist = np.bincount(idx, minlength=bins).astype(float)
    total = values.size
    i = np.arange(bins)
    wb = np.cumsum(hist)
    sb = np.cumsum(i * hist)
    s = sb[-1]
    wf = total - wb
    with np.errstate(divide="ignore", invalid="ignore"):
        between = wb * wf * (sb / wb - (s - sb) / wf) ** 2
    between[(wb == 0) | (wf == 0)] = 0
    thr = int(np.argmax(between)) if between.max() > 0 else 0
    return lo + (thr + 1) * w


def read_exif(path: Path) -> dict | None:
    try:
        with open_photo(path) as im:
            ex = im.getexif()
    except Exception:  # malformed EXIF is not fatal
        return None
    if not ex:
        return None
    sub = ex.get_ifd(0x8769) if 0x8769 in ex else {}
    gps = ex.get_ifd(0x8825) if 0x8825 in ex else {}

    def ratio(v):
        try:
            return float(v)
        except (TypeError, ValueError, ZeroDivisionError):
            return None

    def dms(v, ref):
        if not v or len(v) < 3:
            return None
        d, m, s = (ratio(x) for x in v[:3])
        if None in (d, m, s):
            return None
        x = d + m / 60 + s / 3600
        return -x if ref in ("S", "W") else x

    lat = dms(gps.get(2), gps.get(1))
    lon = dms(gps.get(4), gps.get(3))
    alt = ratio(gps.get(6))
    if alt is not None and gps.get(5) in (1, b"\x01"):
        alt = -alt
    info = {
        "make": (str(ex.get(0x010F)).strip("\x00 ") or None) if ex.get(0x010F) else None,
        "model": (str(ex.get(0x0110)).strip("\x00 ") or None) if ex.get(0x0110) else None,
        "dateTime": str(sub.get(0x9003) or ex.get(0x0132) or "").strip("\x00 ") or None,
        "lat": lat if lat is not None and -90 <= lat <= 90 else None,
        "lon": lon if lon is not None and -180 <= lon <= 180 else None,
        "altitude": alt if lat is not None else None,
    }
    return info if any(v is not None for v in info.values()) else None


def _stats(values: np.ndarray) -> dict | None:
    """Summary statistics of a pixel sample, or None when it is empty."""
    s = summarize(values)
    return s.dict() if s else None


def vari_note(left: dict) -> str:
    n = left["undefined"] + left["outOfRange"]
    parts = [f"{left['undefined']:,} where G + R − B is within ±1, so the index is undefined" if left["undefined"] else "",
             f"{left['outOfRange']:,} where it falls outside −1 to 1 (TerraX leaves these out)" if left["outOfRange"] else ""]
    # Outside −1…1 exactly when 2·min(G, R) < B < 2·max(G, R): bluish pixels, but also strongly red or magenta ones.
    return (f"VARI statistics leave out {n:,} of {left['of']:,} pixels ({n / left['of'] * 100:.1f} %): {'; '.join(x for x in parts if x)}. "
            "VARI leaves −1 to 1 exactly when blue lies between twice the smaller and twice the larger of green and red: often bluish water, "
            "sky or shadow, but also strongly red or magenta surfaces. The VARI mean describes the rest of the image.")


#: Single-channel modes Pillow uses for 16-bit greyscale PNGs. Converting them straight to RGB clips every value above 255
#: to white, so they are first scaled from 0–65535 to 0–255.
SIXTEEN_BIT = ("I;16", "I;16B", "I;16L", "I;16N", "I")


def _sixteen_to_8(im: Image.Image) -> Image.Image:
    a = np.asarray(im, dtype=np.float64) / 257.0  # 65535 / 255 = 257
    return Image.fromarray(np.clip(np.rint(a), 0, 255).astype(np.uint8), "L")


def _too_large(filename: str, message: str) -> str:
    import re

    limit = 2 * (Image.MAX_IMAGE_PIXELS or 0) / 1e6
    m = re.search(r"\((\d+) pixels\)", message)
    size = f" is {int(m.group(1)) / 1e6:,.0f} megapixels, which" if m else ""
    return (f"{filename}{size} is more than the {limit:,.0f} megapixels TerraX opens, a guard against files that expand to fill memory. "
            "Save a smaller copy (half the width and height is a quarter of the pixels) and upload that; vegetation cover is measured at "
            f"{MAX_SIDE} pixels on the longer side in any case.")


def _load_rgba(path: Path, filename: str) -> tuple[np.ndarray, int, int]:
    """The image as RGBA at most MAX_SIDE pixels on a side, upright per its EXIF orientation, and its full upright size.

    Memory stays small for large drone photos: a JPEG is decoded straight at a reduced scale (libjpeg DCT scaling, never
    below the analysis size) and every image is shrunk in its own mode before the RGBA copy is made.
    """
    try:
        im: Image.Image = open_photo(path)
    except Image.DecompressionBombError as e:
        raise ValueError(_too_large(filename, str(e))) from None
    except Exception:
        raise ValueError(f"{filename} could not be decoded as an image. Use JPG, PNG, WebP or HEIC (for GeoTIFFs use the Satellite imagery tool).") from None
    try:
        sw, sh = im.size  # stored size, before any EXIF rotation
        s = min(1.0, MAX_SIDE / max(sw, sh))
        aw, ah = max(1, round(sw * s)), max(1, round(sh * s))
        if im.format == "JPEG" and s < 1:
            im.draft(im.mode, (aw, ah))
        im.load()
        if im.mode in SIXTEEN_BIT:
            im = _sixteen_to_8(im)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA")
        if im.size != (aw, ah):
            im = im.resize((aw, ah), Image.Resampling.BILINEAR)
        turned = im.getexif().get(0x0112) in (5, 6, 7, 8)  # EXIF orientations that swap width and height
        im = ImageOps.exif_transpose(im.convert("RGBA"))
    except Exception:
        raise ValueError(f"{filename} could not be decoded as an image. Use JPG, PNG, WebP or HEIC (for GeoTIFFs use the Satellite imagery tool).") from None
    width, height = (sh, sw) if turned else (sw, sh)
    return np.asarray(im), width, height


def analyze_photo(path: Path, filename: str) -> dict:
    rgba, width, height = _load_rgba(path, filename)
    ah, aw = rgba.shape[:2]
    opaque = rgba[..., 3] >= 128
    px = rgba[opaque][:, :3].astype(np.float64)
    if not px.size:
        raise ValueError(f"{filename} has no visible pixels.")
    R, G, B = px[:, 0], px[:, 1], px[:, 2]
    L = 0.2126 * R + 0.7152 * G + 0.0722 * B  # Rec. 709 luma (gamma-encoded)
    total = R + G + B
    exg = np.where(total > 0, (2 * G - R - B) / np.where(total > 0, total, 1), 0).astype(np.float32)
    d = G + R - B
    with np.errstate(divide="ignore", invalid="ignore"):
        v = (G - R) / d
    defined = np.abs(d) >= 1
    in_range = defined & (v >= -1) & (v <= 1)
    vari = v[in_range]
    vari_left_out = {"undefined": int((~defined).sum()), "outOfRange": int((defined & ~in_range).sum()), "of": int(v.size)}
    otsu_thr = otsu(exg)
    thr = max(0.0, otsu_thr)
    quality = split_quality(exg, thr)
    warning = cover_warning(exg, otsu_thr, quality)
    mask = np.zeros((ah, aw), dtype=bool)
    mask[opaque] = exg > thr
    veg = float((exg > thr).sum() / exg.size)
    return {
        "filename": filename, "sizeBytes": path.stat().st_size, "width": width, "height": height, "aw": aw, "ah": ah,
        "channels": {"r": _stats(R), "g": _stats(G), "b": _stats(B)},
        "vari": _stats(vari), "variLeftOut": vari_left_out, "exgThreshold": thr, "vegetationFraction": veg, "separation": quality["separation"], "coverWarning": warning,
        "brightness": _stats(L), "exif": read_exif(path),
        "notes": [
            *([warning] if warning else []),
            "VARI = (G − R) / (G + R − B) (Gitelson et al. 2002); ExG = 2g − r − b on chromatic coordinates (Woebbecke et al. 1995).",
            *([vari_note(vari_left_out)] if vari_left_out["undefined"] or vari_left_out["outOfRange"] else []),
            f"Vegetation cover: pixels with ExG above an Otsu (1979) threshold of {thr:.3f} (never below 0)"
            + (f"; the two classes are {quality['separation']:.1f} within-class SDs apart ({SEPARATION_MIN} for two equal classes that only just form two peaks)."
               if quality["separation"] is not None else "."),
            "Ordinary images have no calibrated reflectance, georeferencing or near-infrared band: haze, shadows, white balance and JPEG compression change the result. Treat it as a relative estimate; use the Satellite imagery tool with multispectral GeoTIFFs for NDVI.",
            f"Analysed at {aw}×{ah} (downsampled from {width}×{height})." if width != aw else "Analysed at full resolution.",
        ],
        "_rgba": rgba, "_mask": mask,
    }


def exif_line(e: dict | None) -> str | None:
    if not e:
        return None
    import re

    parts = []
    if e.get("make") or e.get("model"):
        parts.append("camera " + " ".join(x for x in (e.get("make"), e.get("model")) if x))
    if e.get("dateTime"):
        when = re.sub(r"^(\d{4}):(\d{2}):(\d{2})", r"\1-\2-\3", e["dateTime"])
        parts.append(f"taken {when} (camera clock)")
    if e.get("lat") is not None and e.get("lon") is not None:
        alt = f", {fmt(e['altitude'])} m" if e.get("altitude") is not None else ""
        parts.append(f"GPS {e['lat']:.6f}, {e['lon']:.6f}{alt}")
    return f"- EXIF: {'; '.join(parts)}" if parts else None


def _vari_share(x: dict) -> str:
    left = x.get("variLeftOut") or {}
    n = left.get("undefined", 0) + left.get("outOfRange", 0)
    return f" ({left['of'] - n:,} of {left['of']:,} pixels; see Method)" if n else ""


def photo_markdown(p: dict, q: dict | None) -> str:
    vari = lambda x: (f"{fmt(x['vari']['mean'])} ± {fmt(x['vari']['sd'])}" + _vari_share(x)) if x["vari"] else "—"
    lines = ["## Dataset", "", f"- File: {p['filename']} ({format_bytes(p['sizeBytes'])}, {p['width']} × {p['height']} px, RGB image without georeferencing)",
             *[x for x in [exif_line(p["exif"])] if x], "", "## Results", "", "| Measure | Value |", "|---|---|",
             f"| Vegetation cover (ExG + Otsu) | {p['vegetationFraction'] * 100:.1f} % of the image |", f"| VARI mean ± SD | {vari(p)} |",
             f"| Mean brightness, Rec. 709 luma (0–255) | {fmt(p['brightness']['mean'])} |",
             f"| Mean R / G / B | {fmt(p['channels']['r']['mean'])} / {fmt(p['channels']['g']['mean'])} / {fmt(p['channels']['b']['mean'])} |", "", *([f"- {p['coverWarning']}", ""] if p.get("coverWarning") else [])]
    if q:
        vm = lambda x: fmt(x["vari"]["mean"]) if x["vari"] else "—"
        dv = fmt(q["vari"]["mean"] - p["vari"]["mean"]) if p["vari"] and q["vari"] else "—"
        lines += [f"### Compared with {q['filename']}", "", "| Measure | This photo | Other photo | Change |", "|---|---|---|---|",
                  f"| Vegetation cover | {p['vegetationFraction'] * 100:.1f} % | {q['vegetationFraction'] * 100:.1f} % | {(q['vegetationFraction'] - p['vegetationFraction']) * 100:.1f} percentage points |",
                  f"| VARI mean | {vm(p)} | {vm(q)} | {dv} |",
                  f"| Mean brightness | {fmt(p['brightness']['mean'])} | {fmt(q['brightness']['mean'])} | {fmt(q['brightness']['mean'] - p['brightness']['mean'])} |", "",
                  *[x for x in [exif_line(q["exif"])] if x],
                  *([f"- {q['filename']}: {q['coverWarning']}"] if q.get("coverWarning") else []),
                  "- The comparison is of whole-image fractions; the photos are not co-registered. It is meaningful only for the same scene and framing, similar light and camera settings. A large brightness change is a warning sign.", ""]
    lines += ["## Method and limits", "", *[f"- {n}" for n in p["notes"] if n != p.get("coverWarning")]]
    return "\n".join(lines)


def photo_map(photos: list[dict]) -> dict | None:
    pts = [p for p in photos if p["exif"] and p["exif"].get("lat") is not None and p["exif"].get("lon") is not None]
    if not pts:
        return None
    lats = [p["exif"]["lat"] for p in pts]
    lons = [p["exif"]["lon"] for p in pts]
    pad = 0.002
    return {"bounds": [[min(lats) - pad, min(lons) - pad], [max(lats) + pad, max(lons) + pad]],
            "geojson": {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": p["filename"]}, "geometry": {"type": "Point", "coordinates": [p["exif"]["lon"], p["exif"]["lat"]]}} for p in pts]}}
