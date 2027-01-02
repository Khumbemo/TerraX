"""Tree biomass and carbon from a field inventory (DBH, height, wood density).

Above-ground biomass (AGB, kg dry matter per tree):

* with height: Chave et al. 2014 (Glob. Change Biol. 20:3177), eq. 4:
  AGB = 0.0673 × (ρ D² H)^0.976  (D cm, H m, ρ g/cm³)
* without height, with the bioclimatic stress E: eq. 7:
  AGB = exp(−1.803 − 0.976 E + 0.976 ln ρ + 2.673 ln D − 0.0299 (ln D)²)
* without height or E: Chave et al. 2005 (Oecologia 145:87), model II.3:
  AGB = ρ × exp(a + b ln D + 0.207 (ln D)² − 0.0281 (ln D)³)

Below-ground biomass from IPCC (2006) Vol. 4 Table 4.4 root-to-shoot ratios;
carbon fraction 0.47 (IPCC 2006 Table 4.3); CO₂e = C × 44/12.
"""

from __future__ import annotations

import csv
import io
import itertools
import math
import re
from typing import Any, TypedDict

from scipy.stats import t as student_t

from ...processing.biomass import ROOT_SHOOT
from ...processing.stats import fmt


class Chave2005(TypedDict):
    a: float
    b: float
    label: str


CHAVE2005: dict[str, Chave2005] = {
    "dry": {"a": -0.667, "b": 1.784, "label": "Dry (< 1,500 mm rain, > 5 dry months)"},
    "moist": {"a": -1.499, "b": 2.148, "label": "Moist (1,500–3,500 mm rain)"},
    "wet": {"a": -1.239, "b": 1.98, "label": "Wet (> 3,500 mm rain, no dry season)"},
}
DEFAULT_PARAMS = {"defaultDensity": 0.57, "densities": {}, "forestType": "moist", "stressE": None, "rootShoot": "trop-moist", "carbonFraction": 0.47, "minDbh": 5.0, "plotAreaM2": 0.0}
DIAMETER_CLASSES = [5, 10, 20, 30, 40, 50, 60, 80, 100, math.inf]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9#%]+", "", s.lower())


def _words(title: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", title.lower())


def _find(header: list[str], names: list[str], short: str = "") -> int:
    """The column a title names: the same title, else one that begins with a name, else one whose first word is a `short` form (a
    pattern). One letter must be a word of its own: "D (cm)" is a diameter, "District" is not."""
    h = [_norm(x) for x in header]
    for n in names:
        if _norm(n) in h:
            return h.index(_norm(n))
    for n in names:
        for i, x in enumerate(h):
            if len(_norm(n)) > 1 and x.startswith(_norm(n)):
                return i
    return next((i for i, x in enumerate(header) if short and re.fullmatch(short, "".join(_words(x)[:1]))), -1)


#: First words of a diameter and a height title besides DBH, Diameter and Height ("D (cm)", "D1.3", "Dia", DAP and DHP in Spanish, Portuguese and French, "H_m", "Ht (ft)", "Htot", "Höhe").
SHORT_DIAMETER = r"d(cm)?|dia|dap|dhp"
SHORT_HEIGHT = r"h(m|tot|total)?|ht|hts|hgt|hauteur|höhe|hoehe|hoogte"


def _count_column(header: list[str]) -> int:
    """The column with the number of stems in each row: Abundance, Count, Trees, N or "No. of trees". A bare "No.", "Nr" or "Number" gives
    the number of a tree, and N beside E is a coordinate."""
    def rank(title: str) -> int | None:
        w = _words(title)
        if not w or {"per", "ha", "hectare"} & set(w):
            return None
        if w[0] in ("abundance", "count", "counts", "trees"):
            return ("abundance", "count", "counts").index(w[0]) if w[0] != "trees" else 4
        things = r"(trees|stems|individuals|plants|saplings|seedlings|inds?)\b"
        if re.match(rf"(n|no|nos|nr|num|number)( of)? {things}|(n|no|nos|nr|num|number) of (tree|stem|individual|plant|sapling|seedling)\b", " ".join(w)):
            return 3
        return 5 if title.strip().lower() == "n" and not any(_words(x)[:1] in (["e"], ["easting"]) for x in header) else None

    ranks = [(k, i) for i, x in enumerate(header) if (k := rank(x)) is not None]
    return min(ranks)[1] if ranks else -1


def _numbers_rows(values: list[tuple[str, float | None]]) -> bool:
    """Whether the (plot, value) pairs number the rows: each value is one more than the last, or starts again at 1 in a new plot."""
    followed = False
    for (p, a), (q, b) in itertools.pairwise(values):
        if a is None or b is None or not (b == a + 1 or (q != p and b == 1)):
            return False
        followed = followed or b == a + 1
    return followed and len(values) >= 3


def _num(v) -> float | None:
    if v is None:
        return None
    s = str(v).strip().replace(",", ".", 1)
    if not s or s in ("—", "-"):
        return None
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


#: Units a column title can name, as (word, factor to the unit used here, name shown). Titles without one are read as cm, m and m².
#: The unit used here comes first: "Diameter in cm" is in centimetres, not inches.
DIAMETER_UNITS = [("cm", 1.0, "cm"), ("mm", 0.1, "millimetres"), ("in", 2.54, "inches"), ("inch", 2.54, "inches"), ("inches", 2.54, "inches")]
HEIGHT_UNITS = [("m", 1.0, "m"), ("cm", 0.01, "centimetres"), ("ft", 0.3048, "feet"), ("feet", 0.3048, "feet"), ("foot", 0.3048, "feet")]
AREA_UNITS = [("m2", 1.0, "m²"), ("ha", 1e4, "hectares"), ("hectare", 1e4, "hectares"), ("hectares", 1e4, "hectares"),
              ("acre", 4046.8564224, "acres"), ("acres", 4046.8564224, "acres")]


def _unit(title: str, units: list[tuple[str, float, str]]) -> tuple[float, str]:
    """The factor and name of the unit a column title gives, e.g. "DBH (in)", "height_ft" or "Area_ha"."""
    words = re.findall(r"[a-z]+\d?", title.lower().replace("²", "2"))[1:]  # the first word is the quantity
    if units is DIAMETER_UNITS and re.search(r"\(\s*(m|met(er|re)s?)\s*\)", title, re.I):
        return 100.0, "metres"  # only in brackets: "DBH at 1.3 m" gives the height it was measured at
    return next(((k, name) for w, k, name in units if w in words), units[0][1:])


MAX_DBH = 1500.0  # cm; wider than any measured tree trunk, so such values are entry or unit errors
MM_LIKELY_MEDIAN = 100.0  # cm; a median trunk diameter this large means the column is almost certainly in millimetres
MAX_HEIGHT = 120.0  # m; the tallest measured tree (a coast redwood) is about 116 m, so taller values are entry or unit errors
FEET_LIKELY_MEDIAN = 50.0  # m; a median tree height this large suggests heights in feet


def is_inventory_header(row: list[str]) -> bool:
    return any(re.match(r"^(dbh|gbh|girth|diameter|circumference|cbh)", c.strip(), re.I) for c in row)


def _rows(table: str | list[list[str]]) -> list[list[str]]:
    return list(csv.reader(io.StringIO(table.lstrip("\ufeff")))) if isinstance(table, str) else table


def parse_inventory(table: str | list[list[str]], filename: str) -> dict:
    """A tree inventory from CSV text, or from the rows `table.text_rows` read from any delimited file or workbook."""
    rows = _rows(table)
    hi = next((i for i, r in enumerate(rows) if is_inventory_header(r)), -1)
    if hi < 0:
        raise ValueError(f"{filename} has no DBH or girth (GBH) column. Add a column named DBH (cm) or GBH (cm).")
    header = [c.strip() for c in rows[hi]]
    col = {
        "survey": _find(header, ["Survey"]), "plot": _find(header, ["Q#", "Quadrat", "Plot", "PlotID", "Plot_ID", "Subplot"]),
        "size": _find(header, ["Size", "PlotArea", "Plot_area", "Area_m2", "Area"]), "species": _find(header, ["Species", "ScientificName", "Taxon", "Name"]),
        "status": _find(header, ["Status", "TreeStatus", "Condition"]), "count": _count_column(header),
        "dbh": _find(header, ["DBH", "DBH_cm", "Diameter", "Diam", "D"], SHORT_DIAMETER), "gbh": _find(header, ["GBH", "GBH_cm", "Girth", "CBH", "Circumference"]),
        "height": _find(header, ["Height", "Height_m", "H", "TreeHeight"], SHORT_HEIGHT), "measHt": _find(header, ["DBH_MeasHt", "MeasHeight", "POM"]),
    }
    is_fc = col["survey"] >= 0 and col["plot"] >= 0 and "DBH_MeasHt" in header
    get = lambda r, k: r[col[k]] if 0 <= col[k] < len(r) else None
    trees: list[dict[str, Any]] = []
    warnings, gbh_used = [], 0
    counted: list[tuple[str, float | None]] = []  # the plot and the number in the count column of each row
    factor = {"dbh": 1.0, "gbh": 1.0, "height": 1.0, "size": 1.0}
    for key, units in (("dbh", DIAMETER_UNITS), ("gbh", DIAMETER_UNITS), ("height", HEIGHT_UNITS), ("size", AREA_UNITS)):
        if col[key] >= 0:
            factor[key], unit = _unit(header[col[key]], units)
            if factor[key] != 1:
                warnings.append(f"“{header[col[key]]}” was read as {unit} and converted to {units[0][2]}.")

    def measure(r, key: str) -> float | None:
        v = _num(get(r, key))
        return None if v is None else v * factor[key]

    for r in rows[hi + 1 :]:
        if all(not c.strip() for c in r):
            if is_fc:
                break  # Forest-Capture puts transect/point tables after a blank row
            continue
        if r and r[0].strip().startswith("---"):
            break
        dbh_raw, gbh_raw = measure(r, "dbh"), measure(r, "gbh")
        # Text or a negative number where a diameter was typed is an entry error; 0 or blank means not measured (seedlings).
        entered = any((get(r, k) or "").strip() not in ("", "—", "-") and ((x := _num(get(r, k))) is None or x < 0) for k in ("dbh", "gbh"))
        dbh = dbh_raw if dbh_raw and dbh_raw > 0 else None
        src = "DBH" if dbh else None
        if not dbh and gbh_raw and gbh_raw > 0:
            dbh, src = gbh_raw / math.pi, "GBH"
            gbh_used += 1
        h = measure(r, "height")
        count = _num(get(r, "count"))
        plot = " · ".join(x for x in [(get(r, "survey") or "").strip(), (get(r, "plot") or "").strip()] if x) or "All trees"
        counted.append((plot, count))
        trees.append({
            "plot": plot, "plotAreaM2": (measure(r, "size") or 0) if col["size"] >= 0 else 0,
            "species": (get(r, "species") or "").strip() or "Unidentified", "dbh": dbh, "dbhFrom": src,
            "height": h if h and h > 0 else None, "status": (get(r, "status") or "").strip().lower() or "live",
            "count": 1 if is_fc and dbh else (round(count) if count and count > 0 else 1), "measHeight": _num(get(r, "measHt")),
            "dbhBad": dbh is None and entered,
        })
    if not trees:
        raise ValueError(f"{filename} has a header but no tree rows.")
    if col["count"] >= 0 and not is_fc:
        title = header[col["count"]]
        measured = [t for t in trees if t["dbh"]]
        stems = sum(t["count"] for t in measured)
        if _words(title) in (["n"], ["trees"]) and _numbers_rows(counted):
            for t in trees:
                t["count"] = 1
            warnings.append(f"“{title}” numbers the rows (1, 2, 3 …), so every row was read as one tree. If it holds the number of stems, name the column Count.")
        elif stems != len(measured):
            warnings.append(f"“{title}” was read as the number of stems in each row: {stems} stems in {len(measured)} rows with a diameter. "
                            "If it holds something else, such as tree numbers, rename or remove that column.")
    if gbh_used:
        warnings.append(f"{gbh_used} row{'' if gbh_used == 1 else 's'} had girth only; DBH = GBH / π.")
    if col["height"] < 0:
        warnings.append("No height column: biomass uses a diameter-only equation, which is less accurate.")
    return {"filename": filename, "format": "Forest-Capture" if is_fc else "Generic", "trees": trees, "warnings": warnings}


#: Fewest measured heights for a local height–diameter model; with fewer, trees without height use a diameter-only equation.
MIN_HD_TREES = 20


class HeightModel(TypedDict):
    coef: list[float]  # ln H = a + b ln D (+ c (ln D)²)
    form: str
    rse: float
    n: int
    dRange: tuple[float, float]
    hMax: float


def fit_height_model(pairs: list[tuple[float, float, int]]) -> HeightModel | None:
    """A local height–diameter model from measured trees (D cm, H m, stems): ln H = a + b ln D + c (ln D)², the "log2" model of
    the BIOMASS package (Réjou-Méchain et al. 2017), or ln H = a + b ln D when the quadratic is not concave. Predictions use the
    log-normal correction exp(RSE²/2) and are capped at the tallest measured tree, so no height beyond the data is invented."""
    import numpy as np

    n = sum(k for *_, k in pairs)
    if n < MIN_HD_TREES or len({d for d, *_ in pairs}) < 3:
        return None
    ld = np.log([d for d, *_ in pairs])
    lh = np.log([h for _, h, _ in pairs])
    w = np.array([k for *_, k in pairs], dtype=float)
    for form, cols in (("log2", [np.ones_like(ld), ld, ld**2]), ("log1", [np.ones_like(ld), ld])):
        x = np.column_stack(cols)
        coef = np.linalg.lstsq(x * np.sqrt(w)[:, None], lh * np.sqrt(w), rcond=None)[0]
        if form == "log2" and coef[2] >= 0:
            continue  # convex in ln D: heights would rise without bound beyond the data
        dof = n - len(coef)
        rse = float(math.sqrt(float((w * (lh - x @ coef) ** 2).sum()) / dof)) if dof > 0 else 0.0
        ds = [d for d, *_ in pairs]
        return {"coef": [float(c) for c in coef], "form": form, "rse": rse, "n": n, "dRange": (min(ds), max(ds)), "hMax": max(h for _, h, _ in pairs)}
    return None


def predict_height(m: HeightModel, d: float) -> float:
    ln = math.log(d)
    lh = sum(c * ln**i for i, c in enumerate(m["coef"]))
    return min(math.exp(lh + m["rse"] ** 2 / 2), m["hMax"])


#: Chave et al. 2014 eq. 4 in log form, ln AGB = α + β ln(ρD²H) + ε with ε ~ N(0, σ): the mean and covariance of (α, β, σ) over the
#: 1,001 posterior draws the equation's authors ship as `param_4` in the BIOMASS R package (exp(α + σ²/2) = 0.0673, the published
#: coefficient). α and β are strongly correlated (r = −0.965), so they are drawn together.
EQ4_MEAN = (-2.761551, 0.975777, 0.357439)
EQ4_COV = ((0.000461197, -5.6898e-05, -9.11e-07), (-5.6898e-05, 7.545e-06, 1.28e-07), (-9.11e-07, 1.28e-07, 1.5972e-05))
MC_DRAWS = 1000


def allometric_draws(trees: list[tuple[int, float, float | None, float, int]], n_plots: int, fixed: list[float], hd: HeightModel | None,
                     draws: int = MC_DRAWS, seed: int = 0) -> list[list[float]]:
    """Monte Carlo AGB (t) per plot for `draws` draws, as BIOMASS's AGBmonteCarlo does for its error sources: the eq. 4 coefficients
    and residual error and, for heights from the local model, that model's residual error. `trees` are (plot, D, measured H or None
    for a modelled height, ρ, stems); `fixed` is the AGB (t) per plot of trees on equations without a known error, added unchanged."""
    import numpy as np

    rng = np.random.default_rng(seed)
    out = np.tile(np.asarray(fixed, dtype=float), (draws, 1))
    if not trees:
        return out.tolist()
    pidx = np.array([x[0] for x in trees])
    ld = np.log([x[1] for x in trees])
    meas = np.array([np.nan if x[2] is None else x[2] for x in trees], dtype=float)
    lrho = np.log([x[3] for x in trees])
    stems = np.array([x[4] for x in trees], dtype=float)
    modelled = np.isnan(meas)
    lh_fixed = np.log(np.where(modelled, 1.0, meas))
    lh_fit = np.polynomial.polynomial.polyval(ld, hd["coef"]) if hd else np.zeros_like(ld)
    for start in range(0, draws, 100):
        b = min(100, draws - start)
        alpha, beta, sigma = rng.multivariate_normal(EQ4_MEAN, EQ4_COV, size=b).T
        lh = np.broadcast_to(lh_fixed, (b, ld.size)).copy()
        if hd is not None and modelled.any():
            lh[:, modelled] = np.minimum(lh_fit[modelled] + rng.normal(0, hd["rse"], (b, int(modelled.sum()))), math.log(hd["hMax"]))
        lagb = alpha[:, None] + beta[:, None] * (lrho + 2 * ld + lh) + rng.normal(size=(b, ld.size)) * np.abs(sigma)[:, None]
        agb = np.exp(lagb) * stems / 1000
        for j in range(b):
            out[start + j] += np.bincount(pidx, weights=agb[j], minlength=n_plots)
    return out.tolist()


def _taxon(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


def is_density_header(row: list[str]) -> bool:
    header = [c.strip() for c in row]
    return _find(header, SPECIES_NAMES) >= 0 and _find(header, DENSITY_NAMES) >= 0


SPECIES_NAMES = ["Binomial", "Species", "ScientificName", "Taxon", "Name"]
DENSITY_NAMES = ["Wood density", "WoodDensity", "WD", "WSG", "Density", "SpecificGravity"]


def parse_density_table(table: str | list[list[str]], filename: str) -> dict:
    """A wood density table: one row per species (or per species and region, as in the Global Wood Density Database), with a
    species or binomial column and a density column in g/cm³. Repeated species are averaged; the genus mean is the mean of its
    species' means."""
    rows = _rows(table)
    if not rows:
        raise ValueError(f"{filename} is empty.")
    header = [c.strip() for c in rows[0]]
    si = _find(header, SPECIES_NAMES)
    di = _find(header, DENSITY_NAMES)
    if si < 0 or di < 0:
        raise ValueError(f"{filename} needs a species (or binomial) column and a wood density column (g/cm³).")
    sums: dict[str, list[float]] = {}
    bad = 0
    for r in rows[1:]:
        if len(r) <= max(si, di) or not r[si].strip():
            continue
        v = _num(r[di])
        if v is None or not 0.08 <= v <= 1.5:
            bad += 1
            continue
        sums.setdefault(_taxon(r[si]), []).append(v)
    if not sums:
        raise ValueError(f"{filename} has no rows with a species and a wood density between 0.08 and 1.5 g/cm³.")
    species = {k: sum(v) / len(v) for k, v in sums.items()}
    genera: dict[str, list[float]] = {}
    for k, v in species.items():
        genera.setdefault(k.split(" ")[0], []).append(v)
    return {"filename": filename, "species": species, "genus": {g: sum(v) / len(v) for g, v in genera.items()}, "skipped": bad}


def resolve_density(name: str, p: dict) -> tuple[float, str]:
    """Wood density for a species: typed in for it, else the table's species mean, else its genus mean, else the default."""
    if name in p["densities"]:
        return p["densities"][name], "entered"
    table = p.get("densityTable")
    if table:
        k = _taxon(name)
        if k in table["species"]:
            return table["species"][k], "species"
        genus = k.split(" ")[0]
        if genus and genus not in ("unidentified", "indet", "indet.", "unknown") and genus in table["genus"]:
            return table["genus"][genus], "genus"
    return p["defaultDensity"], "default"


def tree_agb(d: float, h: float | None, rho: float, p: dict) -> tuple[float, str]:
    if h is not None and h > 0:
        return 0.0673 * (rho * d * d * h) ** 0.976, "chave2014-h"
    ln = math.log(d)
    e = p.get("stressE")
    if e is not None and math.isfinite(e):
        return math.exp(-1.803 - 0.976 * e + 0.976 * math.log(rho) + 2.673 * ln - 0.0299 * ln * ln), "chave2014-e"
    c = CHAVE2005[p["forestType"]]
    return rho * math.exp(c["a"] + c["b"] * ln + 0.207 * ln * ln - 0.0281 * ln**3), "chave2005"


def _weighted_median(values: list[tuple[float, int]]) -> float | None:
    """Median of values with stem counts."""
    total = sum(n for _, n in values)
    if not total:
        return None
    seen = 0
    for v, n in sorted(values):
        seen += n
        if seen * 2 >= total:
            return v
    return None


def basal_area_m2(d_cm: float) -> float:
    return math.pi / 4 * (d_cm / 100) ** 2


def _estimate(values: list[float]) -> dict:
    n = len(values)
    mean = sum(values) / n
    if n < 2:
        return {"mean": mean, "sd": None, "ci95": None}
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))
    half = float(student_t.ppf(0.975, n - 1)) * sd / math.sqrt(n)
    return {"mean": mean, "sd": sd, "ci95": [mean - half, mean + half]}


def _ratio_estimate(totals: list[float], areas: list[float]) -> dict:
    """Per-area value of plots of any sizes: total ÷ total area (the ratio estimator, Cochran 1977, Sampling Techniques ch. 6),
    with a Student t interval from its standard error √(Σ(yᵢ − R aᵢ)² / (n (n − 1) ā²)). With equal plot sizes this is the
    mean of the plots' per-area values and its usual interval; with unequal sizes a small plot no longer counts as much as a
    large one. `sd` is the standard error × √n (the plots' standard deviation when the sizes are equal)."""
    n = len(totals)
    r = sum(totals) / sum(areas)
    if n < 2:
        return {"mean": r, "sd": None, "ci95": None}
    abar = sum(areas) / n
    se = math.sqrt(sum((y - r * a) ** 2 for y, a in zip(totals, areas, strict=True)) / (n * (n - 1) * abar**2))
    half = float(student_t.ppf(0.975, n - 1)) * se
    return {"mean": r, "sd": se * math.sqrt(n), "ci95": [r - half, r + half]}


def _scale(e: dict, k: float) -> dict:
    return {"mean": e["mean"] * k, "sd": None if e["sd"] is None else e["sd"] * k, "ci95": [e["ci95"][0] * k, e["ci95"][1] * k] if e["ci95"] else None}


def compute_carbon(inv: dict, p: dict) -> dict:
    p = {**DEFAULT_PARAMS, **{k: v for k, v in p.items() if v is not None or k == "stressE"}}
    zone = next((z for z in ROOT_SHOOT if z["id"] == p["rootShoot"]), ROOT_SHOOT[1])
    equations = {"chave2014-h": 0, "chave2014-hd": 0, "chave2014-e": 0, "chave2005": 0}
    usable = lambda t: re.match(r"^live|^alive|^$", t["status"]) and t["dbh"] is not None and p["minDbh"] <= t["dbh"] <= MAX_DBH
    hd = fit_height_model([(t["dbh"], t["height"], t["count"]) for t in inv["trees"] if usable(t) and t["height"] is not None and t["height"] <= MAX_HEIGHT])
    excluded = {"dead": 0, "small": 0, "noDiameter": 0, "noDiameterRows": 0, "badDiameter": 0, "badDiameterRows": 0, "implausible": 0, "large": 0, "badHeight": 0}
    dbhs: list[tuple[float, int]] = []  # (DBH, stems) of the trees used, for the unit check
    heights: list[tuple[float, int]] = []
    mc_trees: list[tuple[int, float, float | None, float, int]] = []  # trees on eq. 4, for the allometric error
    mc_fixed: dict[str, float] = {}  # AGB (t) per plot of trees on diameter-only equations
    plots: dict[str, dict] = {}
    species: dict[str, dict] = {}
    classes = [{"lo": lo, "hi": DIAMETER_CLASSES[i + 1], "trees": 0, "agb": 0.0} for i, lo in enumerate(DIAMETER_CLASSES[:-1])]
    live = {"trees": 0, "basalArea": 0.0, "agb": 0.0}
    d2 = 0.0
    buttress = 0
    conflicts: list[str] = []
    for t in inv["trees"]:
        area = t["plotAreaM2"] if t["plotAreaM2"] > 0 else p["plotAreaM2"]
        pr = plots.get(t["plot"])
        if not pr:
            pr = plots[t["plot"]] = {"plot": t["plot"], "areaM2": area, "trees": 0, "basalArea": 0.0, "agb": 0.0, "agbHa": None, "baHa": None, "stemsHa": None}
        elif area > 0 and pr["areaM2"] > 0 and abs(area - pr["areaM2"]) > 1e-9 and t["plot"] not in conflicts:
            conflicts.append(t["plot"])
        if not re.match(r"^live|^alive|^$", t["status"]):
            excluded["dead"] += t["count"]
            continue
        if t["dbh"] is None and t.get("dbhBad"):
            excluded["badDiameter"] += t["count"]
            excluded["badDiameterRows"] += 1
            continue
        if t["dbh"] is None:
            excluded["noDiameter"] += t["count"]
            excluded["noDiameterRows"] += 1
            continue
        if t["dbh"] < p["minDbh"]:
            excluded["small"] += t["count"]
            continue
        if t["dbh"] > MAX_DBH:
            excluded["implausible"] += t["count"]
            continue
        if t["dbh"] > 212:
            excluded["large"] += t["count"]  # outside the Chave 2014 calibration; still included
        if t["measHeight"] is not None and abs(t["measHeight"] - 1.3) > 0.05:
            buttress += t["count"]
        n = t["count"]
        h = t["height"]
        if h is not None and h > MAX_HEIGHT:
            excluded["badHeight"] += n
            h = None  # treated as not measured
        if h is not None:
            heights.append((h, n))
        dbhs.append((t["dbh"], n))
        rho, rho_from = resolve_density(t["species"], p)
        if h is None and hd is not None:
            agb, eq = tree_agb(t["dbh"], predict_height(hd, t["dbh"]), rho, p)[0], "chave2014-hd"
        else:
            agb, eq = tree_agb(t["dbh"], h, rho, p)
        equations[eq] += n
        if eq in ("chave2014-h", "chave2014-hd"):
            mc_trees.append((list(plots).index(t["plot"]), t["dbh"], h if eq == "chave2014-h" else None, rho, n))
        else:
            mc_fixed[t["plot"]] = mc_fixed.get(t["plot"], 0.0) + agb * n / 1000
        ba = basal_area_m2(t["dbh"])
        live["trees"] += n
        live["basalArea"] += ba * n
        live["agb"] += agb * n
        d2 += t["dbh"] ** 2 * n
        pr["trees"] += n
        pr["basalArea"] += ba * n
        pr["agb"] += agb * n
        sp = species.setdefault(t["species"], {"species": t["species"], "density": rho, "densityDefault": rho_from == "default", "densityFrom": rho_from, "trees": 0,
                                               "basalArea": 0.0, "agb": 0.0, "dSum": 0.0})
        sp["trees"] += n
        sp["basalArea"] += ba * n
        sp["agb"] += agb * n
        sp["dSum"] += t["dbh"] * n
        for c in classes:
            if c["lo"] <= t["dbh"] < c["hi"]:
                c["trees"] += n
                c["agb"] += agb * n
                break
    plot_list = list(plots.values())
    with_area = [x for x in plot_list if x["areaM2"] > 0]
    for x in with_area:
        ha = x["areaM2"] / 10_000
        x["agbHa"] = x["agb"] / 1000 / ha
        x["baHa"] = x["basalArea"] / ha
        x["stemsHa"] = x["trees"] / ha
    warnings = list(inv["warnings"])
    if conflicts:
        warnings.append(f"Plots with rows giving different sizes (the first size was used): {', '.join(conflicts[:5])}.")
    per_ha: dict[str, Any] | None = None  # mixed values (numbers, estimates); mypy ≥ 2.5 would infer a union and reject the arithmetic
    if with_area and len(with_area) == len(plot_list):
        areas = [x["areaM2"] / 10_000 for x in with_area]
        agb_ha = _ratio_estimate([x["agb"] / 1000 for x in with_area], areas)
        rs = zone["ratio"](agb_ha["mean"])
        carbon = _scale(agb_ha, (1 + rs) * p["carbonFraction"])
        per_ha = {"plots": len(with_area), "areaHa": sum(areas), "agb": agb_ha, "bgb": _scale(agb_ha, rs), "carbon": carbon, "co2e": _scale(carbon, 44 / 12),
                  "basalArea": _ratio_estimate([x["basalArea"] for x in with_area], areas), "stems": _ratio_estimate([float(x["trees"]) for x in with_area], areas),
                  "rootShoot": rs, "equalSizes": len({x["areaM2"] for x in with_area}) == 1}
    elif with_area:
        warnings.append(f"{len(plot_list) - len(with_area)} of {len(plot_list)} plots have no size, so per-hectare values are not given. Enter a plot size to use for all plots.")
    agb_t = live["agb"] / 1000
    rs_m = per_ha["rootShoot"] if per_ha else zone["ratio"](math.inf)
    cf = p["carbonFraction"]
    measured = {"agb": agb_t, "bgb": agb_t * rs_m, "carbon": agb_t * (1 + rs_m) * cf, "co2e": agb_t * (1 + rs_m) * cf * 44 / 12, "rootShoot": rs_m}
    if mc_trees:
        sims = allometric_draws(mc_trees, len(plot_list), [mc_fixed.get(x["plot"], 0.0) for x in plot_list], hd)
        totals = sorted(sum(s) for s in sims)
        q = lambda v, f: v[min(len(v) - 1, max(0, round(f * (len(v) - 1))))]
        measured["agbAllometric95"] = [q(totals, 0.025), q(totals, 0.975)]
        if per_ha:
            area = per_ha["areaHa"]
            rk = [x / area for x in totals]
            mean_r = sum(rk) / len(rk)
            sd_a = math.sqrt(sum((x - mean_r) ** 2 for x in rk) / (len(rk) - 1))
            e = per_ha["agb"]
            h_s = (e["ci95"][1] - e["mean"]) if e["ci95"] else 0.0
            h = math.sqrt(h_s**2 + (1.96 * sd_a) ** 2)  # independent sources: half-widths add in quadrature (IPCC 2006 Vol. 1 Ch. 3, Approach 1)
            e.update({"allometricSd": sd_a, "allometric95": [q(rk, 0.025), q(rk, 0.975)], "ci95Total": [e["mean"] - h, e["mean"] + h]})
            k = (1 + per_ha["rootShoot"]) * cf
            for key, f in (("bgb", per_ha["rootShoot"]), ("carbon", k), ("co2e", k * 44 / 12)):
                per_ha[key]["ci95Total"] = [v * f for v in e["ci95Total"]]
    dd = p["defaultDensity"]
    table = p.get("densityTable")
    density_note = []
    if table:
        by = {k: sum(s["trees"] for s in species.values() if s["densityFrom"] == k) for k in ("entered", "species", "genus", "default")}
        density_note = [f"Wood density from {table['filename']} ({len(table['species']):,} species): {by['species']} trees matched by species, {by['genus']} by genus "
                        f"(mean of its species), {by['entered']} typed in, {by['default']} on the default {fmt(dd, 3)} g/cm³."]
        if table["skipped"]:
            warnings.append(f"{table['skipped']} rows of {table['filename']} had no wood density between 0.08 and 1.5 g/cm³ and were skipped.")
    hd_note = []
    if hd is not None and equations["chave2014-hd"]:
        hc = hd["coef"]
        curve = f"ln H = {hc[0]:.3f} + {hc[1]:.3f} ln D" + (f" − {abs(hc[2]):.4f} (ln D)²" if hd["form"] == "log2" else "")
        hd_note = [f"Trees without height ({equations['chave2014-hd']}): height predicted from a height–diameter model fitted to the {hd['n']} measured trees, {curve} "
                   f"(residual SE {hd['rse']:.3f}; × exp(SE²/2) for the log bias; capped at the tallest measured tree, {fmt(hd['hMax'], 3)} m), then the Chave 2014 equation. "
                   f"Measured diameters spanned {fmt(hd['dRange'][0], 3)}–{fmt(hd['dRange'][1], 3)} cm; outside that range the heights are extrapolated."]
    notes = [
        "Above-ground biomass per tree: Chave et al. (2014) pantropical equation AGB = 0.0673 × (ρD²H)^0.976 where height was measured.",
        *(hd_note or [f"Trees without height: Chave et al. (2014) eq. 7 with the site’s environmental stress E = {p['stressE']:g}." if p["stressE"] is not None
                      else f"Trees without height: Chave et al. (2005) {p['forestType']}-forest equation (diameter and wood density only)."]),
        *density_note,
        f"Wood density: {fmt(dd, 3)} g/cm³ unless set per species{' (0.57 is the tropical Asian mean of Brown 1997, FAO Forestry Paper 134)' if dd == 0.57 else ''}. Species values from the Global Wood Density Database (Zanne et al. 2009) improve accuracy.",
        f"Below-ground biomass: IPCC (2006) root-to-shoot ratio for {zone['label'].lower()} ({zone['rule']}); {fmt(rs_m, 2)} applied.",
        f"Carbon = {cf:g} × total biomass (IPCC 2006 default 0.47); CO₂e = C × 44/12.",
        f"Only live stems with DBH ≥ {p['minDbh']:g} cm are included; the Chave 2014 equation was calibrated on trees of 5–212 cm DBH.",
        "Per hectare = total over all plots ÷ total plot area (ratio estimator, Cochran 1977), so plots count by their size.",
        "The 95 % interval covers sampling variation between plots (Student t). The wider interval also includes allometric error: 1,000 Monte Carlo draws of the Chave 2014 "
        "eq. 4 coefficients and residual error (σ ≈ 0.357 in log units), with the height-model error for modelled heights, as in BIOMASS’s AGBmonteCarlo, combined with "
        "the sampling interval in quadrature. Not included: diameter and wood-density measurement error, the error of diameter-only equations and of the root-to-shoot ratio.",
    ]
    if excluded["dead"]:
        warnings.append(f"{excluded['dead']} dead stems or stumps were excluded from live biomass (dead wood needs a separate method).")
    if excluded["noDiameter"]:
        plants, nrows = excluded["noDiameter"], excluded["noDiameterRows"]
        where = f" in {nrows} row{'s' if nrows != 1 else ''}" if nrows != plants else ""
        warnings.append(f"{plants} plant{'s' if plants != 1 else ''}{where} without a diameter (seedlings, herbs, counts) were left out.")
    if excluded["badDiameterRows"]:
        nb = excluded["badDiameterRows"]
        warnings.append(f"{nb} row{'s' if nb != 1 else ''} had a diameter or girth that is not a number or is negative and {'were' if nb != 1 else 'was'} left out. Check these entries.")
    if excluded["implausible"]:
        warnings.append(f"{excluded['implausible']} stem{'s' if excluded['implausible'] != 1 else ''} with DBH above {MAX_DBH:g} cm {'were' if excluded['implausible'] != 1 else 'was'} left out: no tree trunk is that wide. "
                        "Check for typing errors or diameters entered in millimetres.")
    med_d = _weighted_median(dbhs)
    if med_d is not None and med_d > MM_LIKELY_MEDIAN:
        warnings.insert(0, f"The median trunk diameter is {fmt(med_d, 4)} cm, larger than almost any real tree: the diameters (or girths) were probably entered in "
                           "millimetres. Divide them by 10 or rename the column, then run again; every biomass figure below is far too high otherwise.")
    med_h = _weighted_median(heights)
    if med_h is not None and med_h > FEET_LIKELY_MEDIAN:
        warnings.insert(0, f"The median tree height is {fmt(med_h, 3)} m, unusually tall for a forest plot: heights may be in feet (1 ft = 0.3048 m). Check the height column.")
    if excluded["badHeight"]:
        nb = excluded["badHeight"]
        warnings.append(f"{nb} tree{'s' if nb != 1 else ''} had a height above {MAX_HEIGHT:g} m (taller than any measured tree) and {'were' if nb != 1 else 'was'} treated as "
                        "having no height. Check these entries.")
    if excluded["small"]:
        warnings.append(f"{excluded['small']} stems below {p['minDbh']:g} cm DBH were left out.")
    if excluded["large"]:
        warnings.append(f"{excluded['large']} trees exceed 212 cm DBH, beyond the Chave 2014 calibration range.")
    if buttress:
        warnings.append(f"{buttress} trees were measured at a height other than 1.3 m (buttresses); their DBH was used as recorded.")
    no_h = equations["chave2005"] + equations["chave2014-e"]
    if no_h > 0 and equations["chave2014-h"] > 0:
        warnings.append(f"{no_h} of {live['trees']} trees had no height and used a diameter-only equation: fewer than {MIN_HD_TREES} measured heights, too few for a "
                        "height–diameter model. Measuring the height of a sample of trees across the diameter range improves the estimate.")
    if not per_ha and live["trees"]:
        warnings.append("Without plot sizes the stand biomass class is unknown, so the root-to-shoot ratio for the highest biomass class was used.")
    if not live["trees"]:
        warnings.append("No live trees with a diameter at or above the minimum were found.")
    sp_list = sorted(({**{k: v for k, v in s.items() if k != "dSum"}, "meanDbh": s["dSum"] / s["trees"]} for s in species.values()), key=lambda s: -s["agb"])
    return {
        "filename": inv["filename"], "format": inv["format"], "live": live, "plots": plot_list, "species": sp_list, "perHa": per_ha, "measured": measured,
        "equations": equations,
        "diameterClasses": [{"label": f"≥ {c['lo']}" if c["hi"] == math.inf else f"{c['lo']}–{c['hi']}", "trees": c["trees"], "agb": c["agb"] / 1000} for c in classes],
        "excluded": excluded, "qmd": math.sqrt(d2 / live["trees"]) if live["trees"] else None, "notes": notes, "warnings": warnings,
    }


_DENSITY_FROM = {"default": " (default)", "genus": " (genus mean)"}


def _est(e: dict, unit: str, sig: int = 4) -> str:
    ci = f" (95 % CI {fmt(max(0, e['ci95'][0]), sig)}–{fmt(e['ci95'][1], sig)})" if e["ci95"] else ""
    tot = e.get("ci95Total")
    total = f"; with allometric error {fmt(max(0, tot[0]), sig)}–{fmt(tot[1], sig)}" if tot else ""
    return f"{fmt(e['mean'], sig)} {unit}{ci}{total}"


def carbon_markdown(r: dict) -> str:
    n = len(r["plots"])
    lines = ["## Dataset", "", f"- File: {r['filename']} ({r['format']} inventory); {n} plot{'' if n == 1 else 's'}; {r['live']['trees']} live trees measured", "", "## Results", ""]
    ph = r["perHa"]
    if ph:
        lines += [f"Per hectare, from {ph['plots']} plot{'' if ph['plots'] == 1 else 's'} covering {fmt(ph['areaHa'], 3)} ha:", "", "| Measure | Value |", "|---|---|",
                  f"| Above-ground biomass | {_est(ph['agb'], 't/ha')} |", f"| Below-ground biomass | {_est(ph['bgb'], 't/ha')} |",
                  f"| Carbon stock (AGB + BGB) | {_est(ph['carbon'], 't C/ha')} |", f"| CO₂ equivalent | {_est(ph['co2e'], 't CO₂e/ha')} |",
                  f"| Basal area | {_est(ph['basalArea'], 'm²/ha')} |", f"| Stem density | {_est(ph['stems'], 'stems/ha', 3)} |",
                  f"| Quadratic mean diameter | {fmt(r['qmd'], 3)} cm |", ""]
    m = r["measured"]
    total = r["live"]["agb"] or 1
    lines += ["Measured trees only:", "", f"- Above-ground biomass {fmt(m['agb'], 4)} t; below-ground {fmt(m['bgb'], 4)} t; carbon {fmt(m['carbon'], 4)} t C; {fmt(m['co2e'], 4)} t CO₂e",
              f"- Basal area {fmt(r['live']['basalArea'], 4)} m²", "", "### By species", "", "| Species | Trees | Mean DBH (cm) | Wood density | AGB (t) | Share of AGB |", "|---|---|---|---|---|---|",
              *[f"| {s['species']} | {s['trees']} | {fmt(s['meanDbh'], 3)} | {fmt(s['density'], 3)}{_DENSITY_FROM.get(s.get('densityFrom', ''), '')} | {fmt(s['agb'] / 1000, 4)} | {s['agb'] / total * 100:.1f} % |" for s in r["species"]], ""]
    if n > 1 and ph:
        lines += ["### By plot", "", "| Plot | Area (m²) | Trees | AGB (t/ha) | Basal area (m²/ha) |", "|---|---|---|---|---|",
                  *[f"| {x['plot']} | {fmt(x['areaM2'])} | {x['trees']} | {'—' if x['agbHa'] is None else fmt(x['agbHa'], 4)} | {'—' if x['baHa'] is None else fmt(x['baHa'], 4)} |" for x in r["plots"]], ""]
    lines += ["### Diameter classes (cm)", "", *[f"- {c['label']}: {c['trees']} trees, {fmt(c['agb'], 3)} t AGB" for c in r["diameterClasses"] if c["trees"]], ""]
    if r["warnings"]:
        lines += ["## Data quality", "", *[f"- {w}" for w in r["warnings"]], ""]
    lines += ["## Method and limits", "", *[f"- {x}" for x in r["notes"]]]
    return "\n".join(lines)
