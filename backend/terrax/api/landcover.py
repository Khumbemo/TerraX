"""Map validation: a stratified random sample of a classified map (land cover, forest change or burn severity), and
the accuracy and area estimates from its reference labels (Olofsson et al. 2014)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import auth, storage
from ..auth import Principal, principal
from ..config import settings
from ..processing import emissions as em
from ..processing.accuracy import allocate, assess, stratified_sample
from ..processing.landcover import duplicate_labels, label_key
from ..processing.rio import Raster, grid_to_lonlat_arrays
from ..processing.stats import fmt
from ..processing.table import decode_text, text_rows
from ..signing import sign_urls
from .apart import apart

router = APIRouter()


class SampleRequest(BaseModel):
    total: int | None = Field(None, ge=2, le=20_000)
    minPerClass: int = Field(50, ge=1, le=5_000)
    seed: int = 11
    labels: list[str] | None = None


class AccuracyRequest(BaseModel):
    #: The labelled sample file (CSV or GeoJSON with a "reference" column), or…
    file: str | None = None
    #: …the reference labels themselves, by point id (labelled in the web app); an empty label leaves the point out.
    labels: dict[str, str] | None = Field(None, max_length=20_000)
    #: Years between the two images, for the yearly mean in the forest emissions summary.
    periodYears: float | None = Field(None, gt=0, le=200)


class _Map(BaseModel):
    """What validation needs from a classified map's job, whichever tool made it."""

    labels: list[str]
    file: str
    filename: str


def _job(job_id: str, p: Principal) -> tuple[_Map, Path]:
    try:
        auth.own_job(p, job_id)
        st = storage.job_status(job_id)
    except KeyError:
        raise HTTPException(404, "That map is no longer on the server. Run the analysis again.") from None
    res = storage.job_result(job_id)
    art = storage.job_dir(job_id) / "artifacts"
    if not res or st["tool"] not in ("landcover", "forest"):
        raise HTTPException(400, "Validation needs a classified map: land cover, forest change or burn severity.")
    if not storage.has_artifact(job_id, "classes.npz"):  # fetched from the bucket when it is not on this disk
        raise HTTPException(400, "This result was made before maps could be validated. Run the analysis again.")
    if st["tool"] == "landcover":
        return _Map(labels=res["labels"], file=res["file"], filename=res["landcover"]["filename"]), art
    return _Map(labels=res["labels"], file=res["file"], filename=res["filename"]), art


def _distinct(labels: list[str]) -> None:
    """Reference labels are matched to map classes by name, so two classes with one name cannot be validated."""
    dup = duplicate_labels(labels)
    if dup:
        which = "; ".join(f"classes {', '.join(map(str, ids[:-1]))} and {ids[-1]} are all called “{name}”" if len(ids) > 2 else
                          f"classes {ids[0]} and {ids[1]} are both called “{name}”" for name, ids in dup)
        raise HTTPException(400, f"Each class needs its own name for validation, because reference labels are matched to classes by name: {which}. "
                                 "Rename them (or run the classification with fewer classes) and draw the sample again.")


def _mapped(classes: np.ndarray, row_area: np.ndarray, k: int) -> np.ndarray:
    """Mapped area of classes 1..k (ground units of row_area), counted in row blocks."""
    out = np.zeros(k)
    for r0 in range(0, classes.shape[0], 512):
        block = classes[r0 : r0 + 512]
        for c in range(1, k + 1):
            out[c - 1] += float((block == c).sum(axis=1) @ row_area[r0 : r0 + 512])
    return out


def cochran_n(weights: np.ndarray, user_accuracy: float = 0.8, se: float = 0.01) -> int:
    """Sample size for a target standard error of overall accuracy (Olofsson et al. 2014, eq. 13; Cochran 1977)."""
    s = math.sqrt(user_accuracy * (1 - user_accuracy))
    return math.ceil((float(np.sum(weights)) * s / se) ** 2)


@router.post("/api/jobs/{job_id}/validation/sample")
@router.post("/api/landcover/{job_id}/sample")
def sample(job_id: str, req: SampleRequest, p: Principal = Depends(principal)) -> dict:
    m, art = _job(job_id, p)
    return apart("validation sample", _sample, job_id, req, m, art)


def _sample(job_id: str, req: SampleRequest, m: _Map, art: Path) -> dict:
    d = np.load(art / "classes.npz")
    classes, row_area = d["classes"], d["rowArea"]
    k = len(m.labels)
    labels = [(req.labels[i] if req.labels and i < len(req.labels) and req.labels[i] else m.labels[i]) for i in range(k)]
    _distinct(labels)
    areas = _mapped(classes, row_area, k)
    present = int((areas > 0).sum())
    total = req.total or max(100 * present, req.minPerClass * present)
    sizes = allocate(areas, total, req.minPerClass)
    pts = stratified_sample(classes, list(range(1, k + 1)), sizes, req.seed)
    pts.sort(key=lambda p: (p[2], p[0], p[1]))
    f = storage.get_file(m.file)
    r = Raster(f.path, f.name, max_pixels=settings().max_pixels)
    h, w = classes.shape
    ll = grid_to_lonlat_arrays(r, w, h) if (r.gw, r.gh) == (w, h) else None
    rows = np.array([p[0] for p in pts], dtype=np.float64)
    cols = np.array([p[1] for p in pts], dtype=np.float64)
    lon, lat = ll(cols + 0.5, rows + 0.5) if ll and pts else (None, None)
    ids = [f"S{i + 1:04d}" for i in range(len(pts))]
    feats = []
    lines = io.StringIO()
    out = csv.writer(lines)
    out.writerow(["id", "lon", "lat", "row", "col", "map_class", "reference"])
    for i, (rr, cc, c) in enumerate(pts):
        x = None if lon is None else round(float(lon[i]), 7)
        y = None if lat is None else round(float(lat[i]), 7)
        out.writerow([ids[i], "" if x is None else x, "" if y is None else y, rr, cc, labels[c - 1], ""])
        if x is not None:
            feats.append({"type": "Feature", "properties": {"id": ids[i], "map_class": labels[c - 1], "reference": ""}, "geometry": {"type": "Point", "coordinates": [x, y]}})
    (art / "sample.json").write_text(json.dumps({"labels": labels, "areas": areas.tolist(), "geo": bool(np.any(row_area != 1)),
                                                 "points": [{"id": ids[i], "row": p[0], "col": p[1], "map": p[2]} for i, p in enumerate(pts)]}))
    base = m.filename.rsplit(".", 1)[0]
    (art / f"{base}_validation_sample.csv").write_text(lines.getvalue(), encoding="utf-8")
    def download(label: str, name: str, media: str) -> dict:
        return {"label": label, "filename": name, "url": sign_urls(f"/api/jobs/{job_id}/artifacts/{name}", job_id), "mediaType": media}

    downloads = [download("Validation sample (CSV)", f"{base}_validation_sample.csv", "text/csv")]
    saved = ["sample.json", f"{base}_validation_sample.csv"]
    if feats:
        (art / f"{base}_validation_sample.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}), encoding="utf-8")
        saved.append(f"{base}_validation_sample.geojson")
        downloads.insert(0, download("Validation sample (GeoJSON)", f"{base}_validation_sample.geojson", "application/geo+json"))
    storage.save_artifacts(job_id, *saved)
    # For labelling in the web app: each point and its pixel's outline, without its map class (labels must be made
    # blind to the map), in a shuffled order, since the ids run class by class.
    locations: list[dict] = []
    if ll and pts and lon is not None and lat is not None:
        n = len(pts)
        clon, clat = ll(np.concatenate([cols, cols + 1, cols + 1, cols]), np.concatenate([rows, rows, rows + 1, rows + 1]))
        shuffle = np.random.default_rng(int(hashlib.sha256(f"{job_id}:{req.seed}".encode()).hexdigest()[:8], 16)).permutation(n)
        for i in shuffle:
            ring = [[round(float(clon[i + j * n]), 7), round(float(clat[i + j * n]), 7)] for j in (0, 1, 2, 3, 0)]
            locations.append({"id": ids[i], "lon": round(float(lon[i]), 7), "lat": round(float(lat[i]), 7), "cell": ring})
    weights = areas / areas.sum() if areas.sum() else areas
    unit = "ha" if np.any(row_area != 1) else "px"
    scale = 1e-4 if unit == "ha" else 1.0
    return {
        "points": len(pts), "downloads": downloads, "locations": locations, "labels": labels,
        "allocation": [{"label": labels[i], "mapped": float(areas[i] * scale), "share": float(weights[i]), "n": int(sizes[i])} for i in range(k)], "unit": unit,
        "note": (f"Points are drawn at random within each mapped class: at least {req.minPerClass} per class, the rest in proportion to area (Olofsson et al. 2014). "
                 f"For ±2 % (95 %) on overall accuracy about {cochran_n(weights):,} points are needed if user’s accuracies are near 80 %. "
                 "Label each point’s reference class from field visits or imagery finer than the map, without looking at the map class, then upload the file."),
    }


def _read_labels(path: Path, name: str) -> dict[str, str]:
    """{sample id: reference label} from the returned GeoJSON or table, in the encodings and with the separators that
    spreadsheets save (processing/table.py)."""
    not_it = HTTPException(400, f"{name} is not the labelled sample: a table needs the columns “id” and “reference”, and GeoJSON needs them as properties of its points.")
    found: list[tuple[Any, Any]] = []
    if name.lower().endswith((".geojson", ".json")):
        try:
            fc = json.loads(decode_text(path.read_bytes()))
        except (ValueError, RecursionError):
            raise HTTPException(400, f"{name} is not valid JSON.") from None
        feats = fc.get("features") if isinstance(fc, dict) else None
        for f in feats if isinstance(feats, list) else []:
            if isinstance(f, dict) and isinstance(f.get("properties"), dict):
                p = {str(k).strip().lower(): v for k, v in f["properties"].items()}
                if "id" in p and "reference" in p:
                    found.append((p["id"], p["reference"]))
        if not found:
            raise not_it
    else:
        def names(row: list[str]) -> list[str]:
            return [c.strip().lower() for c in row]

        def is_header(row: list[str]) -> bool:
            return {"id", "reference"} <= set(names(row))

        try:
            rows = text_rows(path, is_header)
        except Exception:  # a damaged workbook, or a field too long to be a table's
            raise not_it from None
        top = next((i for i, r in enumerate(rows) if is_header(r)), None)
        if top is None:
            raise not_it
        at_id, at_ref = names(rows[top]).index("id"), names(rows[top]).index("reference")
        found = [(r[at_id], r[at_ref] if at_ref < len(r) else "") for r in rows[top + 1:] if at_id < len(r)]
    return {str(i).strip(): "" if ref is None else str(ref).strip() for i, ref in found if i not in (None, "")}


@router.post("/api/jobs/{job_id}/validation/accuracy")
@router.post("/api/landcover/{job_id}/accuracy")
def accuracy(job_id: str, req: AccuracyRequest, who: Principal = Depends(principal)) -> dict:
    _job(job_id, who)
    try:
        s = json.loads(storage.artifact_path(job_id, "sample.json").read_text())
    except KeyError:
        raise HTTPException(400, "Create the validation sample first, then label it.") from None
    if req.labels is not None:
        refs = {str(k).strip(): str(v).strip() for k, v in req.labels.items()}
    elif req.file:
        try:
            auth.own_file(who, req.file)
            f = storage.get_file(req.file)
        except KeyError:
            raise HTTPException(404, "The labelled file is no longer on the server. Upload it again.") from None
        refs = _read_labels(f.path, f.name)
    else:
        raise HTTPException(400, "Send the labelled sample file or the labels.")
    labels: list[str] = s["labels"]
    _distinct(labels)  # samples drawn before names had to be distinct
    k = len(labels)
    by_name = {label_key(lab): i for i, lab in enumerate(labels)}
    counts = np.zeros((k, k), dtype=np.int64)
    unknown: set[str] = set()
    missing = 0
    for p in s["points"]:
        ref = refs.get(p["id"], "")
        if not ref:
            missing += 1
            continue
        j = by_name.get(label_key(ref))
        if j is None and ref.isdecimal() and len(ref) < 10 and 1 <= int(ref) <= k:
            j = int(ref) - 1
        if j is None:
            unknown.add(ref)
            continue
        counts[p["map"] - 1, j] += 1
    if unknown:
        raise HTTPException(400, f"Reference labels must be one of the map’s classes ({', '.join(labels)}) or their numbers; found {_some(unknown)}.")
    if not counts.sum():
        raise HTTPException(400, "No sample point has a reference label yet. Fill in the “reference” column and upload the file again.")
    unit = "ha" if s["geo"] else "px"
    areas = np.array(s["areas"]) * (1e-4 if unit == "ha" else 1.0)
    out = assess(counts, areas, labels)
    out.update({"unit": unit, "unlabelled": missing, "markdown": accuracy_markdown(out, unit, missing)})
    validated = _validated_emissions(job_id, out, unit)
    if validated:
        out["emissions"] = validated
        out["markdown"] += "\n\n" + em.emissions_markdown(validated, "CO₂ emissions from the estimated loss area")
        out["reddSummary"] = _redd_summary(job_id, out, validated, req.periodYears)
    return out


def _some(names: set[str], n: int = 10) -> str:
    """The first few names, each cut short, so that a wrong file does not make an endless message."""
    shown = [x if len(x) <= 60 else f"{x[:60]}…" for x in sorted(names)[:n]]
    return ", ".join(shown) + (f" and {len(names) - n:,} more" if len(names) > n else "")


def _redd_summary(job_id: str, acc: dict, validated: dict, period_years: float | None) -> dict:
    """The forest-loss emissions summary (processing/redd.py), saved with the job for download."""
    from ..processing import redd

    res = storage.job_result(job_id) or {}
    r = res.get("result") or {}
    rule = None
    if r.get("mode") == "ndvi" and r.get("forestThreshold") is not None:
        rule = (f"NDVI ≥ {r['forestThreshold']:g} on the earlier image, loss a drop of at least {abs(r.get('lossThreshold', 0)):g} "
                "(a spectral proxy, not the FAO definition of ≥ 10 % canopy cover of trees ≥ 5 m on ≥ 0.5 ha).")
    elif r.get("mode") == "ndvi" and r.get("forestRule"):
        rule = (f"{r['forestRule']} from a forest map at the start, loss a drop in NDVI of at least {abs(r.get('lossThreshold', 0)):g} "
                "(the FAO definition also needs ≥ 0.5 ha and land not mainly in agricultural or urban use).")
    md = redd.summary(res.get("name") or "Forest loss", acc, validated, res.get("emissions"), period_years, rule)
    name = "forest_emissions_summary.md"
    art = storage.job_dir(job_id) / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    (art / name).write_text(md, encoding="utf-8")
    storage.save_artifacts(job_id, name)
    return {"markdown": md, "download": {"label": "Emissions summary (Markdown)", "filename": name,
                                         "url": sign_urls(f"/api/jobs/{job_id}/artifacts/{name}", job_id), "mediaType": "text/markdown"}}


def _validated_emissions(job_id: str, acc: dict, unit: str) -> dict | None:
    """Emissions from the sample's estimated loss area and its 95 % interval, when the forest run estimated emissions."""
    res = storage.job_result(job_id) or {}
    settings_ = (res.get("emissions") or {}).get("settings")
    loss = next((c for c in acc["classes"] if c["label"] == "Forest loss"), None)
    if res.get("tool") != "forest" or not settings_ or loss is None or unit != "ha":
        return None
    s = settings_
    try:
        return em.estimate(max(loss["area"], 0.0), loss["areaCi"], s["agb"], s["agbCi"], zone=s["zone"], ratio=s["ratio"], total_biomass=s["totalBiomass"],
                           carbon_fraction=s["carbonFraction"], carbon_fraction_ci=s["carbonFractionCi"], after_biomass=s["afterBiomass"],
                           area_source="sample", biomass_source=s["biomassSource"])
    except ValueError:
        return None


def accuracy_markdown(a: dict, unit: str, missing: int) -> str:
    def pct(v: float | None, ci: float | None) -> str:
        return "—" if v is None else f"{v * 100:.1f} %" + ("" if ci is None else f" ± {ci * 100:.1f}")

    labels = a["labels"]
    lines = ["", "## Accuracy and area (stratified sample)", "",
             f"- {a['samples']} reference points{f' ({missing} unlabelled points were left out)' if missing else ''}; overall accuracy {pct(a['overallAccuracy'], a['overallCi'])} (95 % CI).", "",
             f"| Class | Mapped ({unit}) | Estimated area ({unit}, 95 % CI) | User’s accuracy | Producer’s accuracy | Points |", "|---|---|---|---|---|---|"]
    for c in a["classes"]:
        ci = "" if c["areaCi"] is None else f" ± {fmt(c['areaCi'], 4)}"
        lines.append(f"| {c['label']} | {fmt(c['mappedArea'], 4)} | {fmt(c['area'], 4)}{ci} | {pct(c['userAccuracy'], c['userCi'])} | {pct(c['producerAccuracy'], c['producerCi'])} | {c['samples']} |")
    lines += ["", "Error matrix of sample counts (rows: map, columns: reference):", "", "| | " + " | ".join(labels) + " |", "|---" * (len(labels) + 1) + "|"]
    lines += [f"| **{labels[i]}** | " + " | ".join(str(x) for x in row) + " |" for i, row in enumerate(a["counts"])]
    lines += ["", "- Method: Olofsson et al. (2014) stratified estimators: cell proportions p̂ᵢⱼ = Wᵢ nᵢⱼ / nᵢ· weight each stratum by its mapped area, so the estimated areas correct the map’s "
              "own pixel counts for its errors. Report these estimates with their confidence intervals rather than the mapped areas."]
    if a["unsampled"]:
        lines.append(f"- No sample points in: {', '.join(a['unsampled'])}; their accuracy and area cannot be estimated.")
    lines.append("- Producer’s accuracy is a ratio of two estimates, so for rare classes with small samples it runs slightly high "
                 "(about 2 points for a class of 1–2 % of the map with 80 points per class, in simulation); its interval is the less reliable one.")
    if a.get("warnings"):
        lines[5:5] = [*(f"> **Interval warning.** {w}" for w in a["warnings"]), ""]  # after the overall accuracy line
    return "\n".join(lines)
