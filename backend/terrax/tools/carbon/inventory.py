"""Reads a tree inventory: what each column of a table holds and in which unit, and which rows are trees.

A column is chosen by the words of its title and by whether it holds anything, never by its first letters alone. Where a table can be
read in more than one way, the choice is written into the warnings, so that a wrong guess can be seen."""

from __future__ import annotations

import csv
import io
import itertools
import math
import re
from collections.abc import Callable
from datetime import date, datetime
from functools import lru_cache
from typing import Any

from ...processing.table import parse_date_cell

# ── Words of a title ─────────────────────────────────────────────────────────

_FIRST = "dbh gbh cbh diameter diam girth circumference height ht area size plot quadrat sub tree total tot stem wood species".split()
_NEXT = [*_FIRST, *"heights stems trees plots quadrats count density name number no nr id code cm mm in inch inches ft feet m ha ac acre acres sq".split()]
_LONGEST_FIRST = sorted(_NEXT, key=len, reverse=True)


def words(title: str) -> list[str]:
    """The words of a title in small letters, also when they are written together: "AreaHa", "DBHin", "plot_id", "Area (m²)"."""
    s = title.replace("²", "2").replace("³", "3").replace("№", "no")
    s = re.sub(r"(?<=[a-zß-ÿ])(?=[A-Z])", " ", s).lower()
    out: list[str] = []
    for w in re.findall(r"(?:ft|cm|m)[23](?!\d)|[^\W\d_]+|\d+|[#%]", s):
        out += (_unglue(w) if len(w) <= 40 and w.startswith(tuple(_FIRST)) else ()) or (w,)
    return out


@lru_cache(maxsize=4096)
def _unglue(w: str) -> tuple[str, ...]:
    """ "plotareaha" → plot, area, ha: the split with the longest first word that leaves only known words. Remembered, because a title
    such as "areammmm…" has very many splits."""
    if w in _NEXT:
        return (w,)
    return next(((n, *rest) for n in _LONGEST_FIRST if w.startswith(n) and (rest := _unglue(w[len(n) :]))), ())


#: Words that turn a title into something about the quantity, not the quantity itself.
_ABOUT = set("class classes date by method note notes remark remarks comment comments observer instrument quality flag error sd se stdev category type photo source reference ref".split())
_ID = set("no nos nr num number id ids code name label ref # n of the".split())
_YEAR = re.compile(r"(?:19|20)\d\d")


def _year(w: list[str]) -> int | None:
    return next((int(x) for x in w if _YEAR.fullmatch(x)), None)


# ── What a title stands for: the lower the rank, the better the match; None for another quantity ─────────────────────

_DIAMETER = {"diameter", "diameters", "diam"}
_SHORT_D = {"d", "dcm", "dmm", "dia", "dap", "dhp"}
_D_REST = {"cm", "mm", "m", "in", "inch", "inches", "ft", "feet", "at", "over", "bark", "ob", "ub", "breast", "height", "of", "measured", "mean"}


def diameter_rank(title: str) -> float | None:
    w = words(title)
    if {"class", "classes"} & set(w) and not (_ABOUT - {"class", "classes"}) & set(w) and ("dbh" in w or w[0] in _DIAMETER):
        return 7  # the middle of a class, in a stand table
    if not w or _ABOUT & set(w) or {"crown", "canopy"} & set(w):
        return None
    if "dbh" in w:
        if {"meas", "ht", "hgt", "measurement", "pom"} & set(w) or w[:2] == ["height", "at"] or ((w[0] in ("height", "h") or w[-1] == "height") and "breast" not in w):
            return None
        return 0 if w[0] == "dbh" and not re.fullmatch(r"\d", "".join(w[1:2])) else 1 if {"mean", "average", "avg"} & set(w) else 2
    if w[0].startswith("dbh"):
        return 2  # DBHOB, over bark
    if w[0].startswith("diam") or (w[0] in ("tree", "stem", "trunk") and _DIAMETER & set(w)):
        return 6 if {"base", "basal", "stump", "ground", "top", "upper"} & set(w) else 3
    if w[0] in _SHORT_D and all(x in _D_REST or x.isdigit() for x in w[1:]):
        return 4
    return None


def girth_rank(title: str) -> float | None:
    w = words(title)
    if not w or _ABOUT & set(w) or {"crown", "canopy"} & set(w):
        return None
    if {"gbh", "cbh"} & set(w):
        return None if {"ht", "hgt", "measurement", "meas"} & set(w) else 0
    return 1 if {"girth", "circumference"} & set(w) or w[0].startswith(("gbh", "cbh", "girth", "circumf")) else None


_HEIGHT = {"height", "heights", "h", "hm", "htot", "ht", "hts", "hgt", "hauteur", "höhe", "hoehe", "hoogte"}
#: Heights of a part of the tree, and heights that are no part of it.
_PART = set("branch branches branching crown base bole merchantable merch commercial clear trunk fork log foliage canopy timber stem".split())
_NO_TREE = set("measurement measure meas measuring pom dbh gbh breast bh buttress stump eye instrument ladder plot above".split())


def height_rank(title: str) -> float | None:
    w = words(title)
    if not _HEIGHT & set(w) or (_ABOUT | _PART | _NO_TREE) & set(w) or (w[:1] == ["h"] and w[1:] == ["1", "3"]):
        return None
    if w[0] not in _HEIGHT and ({"mean", "average", "avg", "max", "maximum", "min", "dominant", "dom", "lorey"} & set(w) or ({"h", "hm"} & set(w) and not {"total", "tree"} & set(w))):
        return None  # of the plot, or an h that is no height
    if {"total", "tot", "htot"} & set(w):
        return 0
    return 1 if w[0] in _HEIGHT else 2


def _height_of_a_part(title: str) -> bool:
    w = set(words(title))
    return bool(w & _HEIGHT) and bool(w & _PART) and not w & (_ABOUT | {"dbh", "gbh", "measurement", "meas"})


_UNIT_OF_AREA = {"m2", "m", "sq", "sqm", "sqft", "ft", "ft2", "feet", "ha", "hectare", "hectares", "ac", "acre", "acres", "square", "metres", "meters", "2", "in"}
_NO_AREA = set("basal crown canopy leaf tree trees stem stems cover name code id no nr number seed fruit diameter dbh gbh girth forest study protected gap pixel grain burnt burned".split())


def size_rank(title: str) -> float | None:
    w = words(title)
    if not {"area", "size", "sizes", "areas"} & set(w) or (_ABOUT | _NO_AREA) & set(w):
        return None
    # The area of a site or a forest, or a total, is not the area that was sampled.
    return {3: 0.0, 2: 1.0, 1: None, 0: 2 if w[0] in ("area", "size") else None}[_level_named(w)]


_FINE = {"quadrat", "quadrats", "quadrant", "quad", "subplot", "subplots"}
_SITE = {"site", "stand", "block", "transect", "compartment", "cluster", "survey"}
#: Names of places that can also describe where in its plot a tree stands.
_PLACE = {"location", "locality", "village", "forest", "district", "region", "zone", "range", "beat"}


def _level_named(w: list[str]) -> int:
    """3 for quadrats and subplots, 2 for plots and sampling units, 1 for sites and the like, 0 for anything else."""
    s = set(w)
    if s & _FINE or ({"sub"} & s and {"plot", "plots", "unit"} & s) or w[:2] == ["q", "#"]:
        return 3
    if {"plot", "plots"} & s or ("unit" in s and {"sampling", "sample"} & s):
        return 2
    return 1 if s & (_SITE | _PLACE) else 0


_MODIFIER = {"sample", "sampling", "permanent", "inventory", "field", "nested", "unit", "sub", "plot", "plots", "study", "vegetation", "tree"}
_NO_PLOT = (_ABOUT - {"ref"}) | set("area size slope elevation altitude aspect radius shape length width lat latitude lon longitude lng x y description status cover year gps dimension dimensions volume biomass condition health state tree trees treatment index".split())


def plot_level(title: str) -> int:
    """The level of the survey design a column names (see `_level_named`); 0 if it does not name one."""
    w = words(re.sub(r"[(\[].*?[)\]]", " ", title))
    if w[:1] == ["q"] and len(w) == 2 and w[1] in ("#", "no", "nr", "id"):
        return 3
    level = _level_named(w)
    names = _FINE | _SITE | _PLACE | _MODIFIER | _ID
    if level and not all(x in names for x in w):
        # "Plot 2023", "Plot east": still a plot unless it is another quantity; for places only their bare names count.
        return level if level > 1 and not _NO_PLOT & set(w) and len(w) <= 4 else 0
    return 0 if level and {"tree", "trees"} & set(w) else level


def count_column(header: list[str]) -> int:
    """The column with the number of stems in each row: Abundance, Count, Stems, Trees, N or "No. of trees". A bare "No.", "Nr" or
    "Number" gives the number of a tree, and N beside E is a coordinate."""
    def rank(title: str) -> int | None:
        w = words(title)
        if not w or ({"per", "ha", "hectare", "%"} | _ABOUT) & set(w):
            return None
        if w[0] in ("abundance", "count", "counts"):
            return ("abundance", "count", "counts").index(w[0])
        things = r"(trees|stems|individuals|plants|saplings|seedlings|inds?)\b"
        if re.match(rf"(n|no|nos|nr|num|number)( of)? {things}|(n|no|nos|nr|num|number) of (tree|stem|individual|plant|sapling|seedling)\b", " ".join(w)):
            return 3
        if w in (["stem", "count"], ["stems", "count"], ["tree", "count"], ["trees", "count"], ["plant", "count"], ["individual", "count"]):
            return 4
        if w in (["stems"], ["individuals"], ["frequency"]) or w[0] == "trees":
            return 5
        return 6 if title.strip().lower() == "n" and not any(words(x)[:1] in (["e"], ["easting"]) for x in header) else None

    ranks = [(k, i) for i, x in enumerate(header) if (k := rank(x)) is not None]
    return min(ranks)[1] if ranks else -1


def density_rank(title: str, table: bool = False) -> float | None:
    """A wood density. In an inventory a bare "Density" can be the density of stems or of the canopy; in a density table it cannot."""
    w = words(title)
    s = set(w)
    if (_ABOUT | {"std", "deviation", "dev", "n", "count", "no", "number", "min", "max", "minimum", "maximum", "range", "cv", "level", "of"}) & s and not (w[:2] == ["wood", "density"] and "of" in s):
        return None
    if not ({"wd", "wsg", "rho", "ρ"} & s or "gravity" in s or {"density", "densities", "wooddensity"} & s):
        return None
    if {"density", "densities"} & s and not {"wood", "basic", "wd"} & s and not table and "g cm" not in " ".join(w):
        return None
    return 0 if {"mean", "average", "avg"} & s else 1


_SPECIES = ["species", "scientificname", "taxon", "name"]


def species_rank(title: str, names: list[str] = _SPECIES) -> float | None:
    """The same title as one of `names`, else one that begins with it; "Species no", "Species count" are numbers."""
    squashed = re.sub(r"[^a-z]+", "", title.lower())
    if {"no", "nr", "number", "count", "richness", "group"} & set(words(title)):
        return None
    for i, n in enumerate(names):
        if squashed == n:
            return i
    if squashed in ("treespecies", "botanicalname", "latinname", "plantspecies"):
        return 5
    return next((10 + i for i, n in enumerate(names) if squashed.startswith(n)), None)


def _genus_column(header: list[str]) -> int:
    return next((i for i, x in enumerate(header) if words(x) in (["genus"], ["genus", "name"], ["genera"])), -1)


def joined_name(genus: str, species: str) -> str:
    """The species' full name from a column for the genus and one for the species."""
    g, s = genus.strip(), species.strip()
    if not g or s.lower().startswith(g.lower() + " "):
        return s
    if not s:
        return f"{g} sp."
    return f"{g} {s}" if s[0].islower() or " " not in s else s


def _measured_at(title: str) -> bool:
    w = set(words(title))
    return "pom" in w or bool({"ht", "height", "hgt"} & w and {"meas", "measurement", "measure"} & w)


def _tree_id_rank(title: str) -> int | None:
    w = words(title)
    if "tag" in w:
        return 0
    if {"tree", "stem", "individual"} & set(w) and set(w) <= {"tree", "stem", "individual"} | _ID:
        return 1
    return 2 if w in (["id"], ["no"], ["#"], ["nr"], ["number"]) else None


def _survey_time(title: str) -> str:
    """ "census" for a year or the number of a survey, "date" for a date, "" for anything else."""
    w = words(title)
    kinds = {"survey", "census", "inventory", "measurement", "measurements", "meas", "measured", "sampling", "field", "visit", "of", "monitoring", "no", "nr", "number", "year", "date", "round", "the", "last", "collection"}
    if not w or not set(w) <= kinds:
        return ""
    return "date" if "date" in w else "census" if {"year", "census", "visit", "round"} & set(w) else ""


# ── Numbers and units ────────────────────────────────────────────────────────

Units = dict[str, tuple[float, str]]


def _units(*rows: tuple[str, float, str]) -> Units:
    return {u: (k, name) for forms, k, name in rows for u in forms.split("|")}


#: Forms of each unit, its factor to the unit used here, and the name shown. Titles without one are read as cm, m and m².
UNITS: dict[str, Units] = {
    "dbh": _units(("cm|cms|centimetre|centimetres|centimeter|centimeters", 1.0, "cm"), ("mm|millimetre|millimetres|millimeter|millimeters", 0.1, "millimetres"), ("inch|inches|in", 2.54, "inches"),
                  ("ft|feet|foot", 30.48, "feet"), ("m|metre|metres|meter|meters", 100.0, "metres")),
    "height": _units(("m|mt|mts|mtr|mtrs|metre|metres|meter|meters", 1.0, "m"), ("cm|cms|centimetre|centimetres|centimeter|centimeters", 0.01, "centimetres"), ("ft|feet|foot", 0.3048, "feet")),
    "size": _units(("m2|m 2|sqm|sq m|square metre|square metres|square meter|square meters", 1.0, "m²"), ("ha|hectare|hectares", 1e4, "hectares"), ("ac|acre|acres", 4046.8564224, "acres"),
                   ("ft2|ft 2|sqft|sq ft|sq feet|square foot|square feet", 0.09290304, "square feet")),
    "density": _units(("g cm3|g cm 3|g cc|t m3|t m 3", 1.0, "g/cm³"), ("kg m3|kg m 3", 0.001, "kg/m³")),
}
UNITS["gbh"] = UNITS["measHt"] = UNITS["dbh"]
BASE = {"dbh": "cm", "gbh": "cm", "height": "m", "size": "m²", "density": "g/cm³"}
#: Nothing real is larger (cm, cm, m, m², g/cm³); a larger "1,000" has a decimal comma.
MAX_DBH = 1500.0  # cm; wider than any measured tree trunk, so such values are entry or unit errors
MAX_HEIGHT = 120.0  # m; the tallest measured tree (a coast redwood) is about 116 m, so taller values are entry or unit errors
SMALLEST_PLOT = 10.0  # m²
_LARGEST = {"dbh": MAX_DBH, "gbh": MAX_DBH * math.pi, "height": MAX_HEIGHT, "size": 1e6, "density": 1.5, "count": math.inf}


def title_unit(title: str, kind: str) -> tuple[float, str] | None:
    """The factor and name of the unit a title gives: "DBH (in)", "height_ft", "Area_ha". None when it gives none."""
    units = UNITS[kind]
    for inside in re.findall(r"[(\[{]([^)\]}]*)[)\]}]", title):
        if (u := units.get(" ".join(words(inside)))) is not None:
            return u
    if kind in ("dbh", "gbh"):  # "DBH at 1.3 m": where it was measured, not its unit
        title = re.sub(r"\d+(?:[.,_]\d+)?[\s_]*(?:cm|mm|m|ft|feet|foot|in|inch|inches)(?![a-zA-Z\d])", " ", title, flags=re.I)
    w = words(title)[1:]  # the first word is the quantity
    text = f" {' '.join(w)} "
    for form, u in units.items():
        # "Diameter measured in plot", "DBH in 2020": the word in, and m or ft in a diameter, are units only at the end.
        if kind in ("dbh", "gbh") and form in ("in", "m", "ft") and w[-1:] != [form]:
            continue
        if f" {form} " in text:
            return u
    return None


BLANK = {"", "-", "--", "---", "–", "—", "na", "n/a", "nan", "null", "none", "nil", ".", "nd", "#n/a"}


def blank(s: str | None) -> bool:
    return s is None or s.strip().lower() in BLANK


_GROUP = re.compile(r"[1-9]\d{0,2}([.,])\d{3}")
_NUMBER = re.compile(r"(?:~|≈|ca\.?|c\.)?\s*([+\-−]?(?:\d[\d.,' \u00a0\u202f]*\d|\d|[.,]\d+))(?:\s*(.*))?", re.S)


def split_number(s: str) -> tuple[str, str] | None:
    """The digits of a cell, without spaces between thousands, and what stands after them."""
    m = _NUMBER.fullmatch(s.strip())
    if not m:
        return None
    digits, rest = m[1].replace("−", "-"), (m[2] or "").strip()
    if re.fullmatch(r"[+-]?\d{1,3}(?:[ '\u00a0\u202f]\d{3})+(?:[.,]\d+)?", digits):
        digits = re.sub(r"[ '\u00a0\u202f]", "", digits)
    return None if re.search(r"[ '\u00a0\u202f]", digits) else (digits, rest)


def to_number(digits: str, thousands: str = "") -> float | None:
    """`thousands` is the mark ("," or ".") that parts thousands where a single one can be read both ways, as in 1,000."""
    marks = re.sub(r"[^.,]", "", digits)
    if len(set(marks)) == 2:  # 1,050.5 or 1.050,5: the last one is the decimal mark
        last = marks[-1]
        if marks.count(last) > 1:
            return None
        digits = digits.replace("." if last == "," else ",", "").replace(last, ".")
    elif len(marks) > 1:
        if not re.fullmatch(r"[+-]?\d{1,3}(?:[.,]\d{3})+", digits):
            return None
        digits = digits.replace(marks[0], "")
    elif marks:
        digits = digits.replace(marks, "" if marks == thousands and _GROUP.fullmatch(digits.lstrip("+-")) else ".")
    try:
        x = float(digits)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def number(v: Any) -> float | None:
    """A number on its own, for tables where a comma can only be a decimal mark (wood densities)."""
    parts = split_number(str(v)) if v is not None else None
    return None if parts is None or parts[1] else to_number(parts[0])


class Numbers:
    """Reads the number columns of one table. Whether 1,000 is a thousand is decided from the other numbers of the table: 12,5 shows
    decimal commas and 12.5 decimal points. Without either it is a thousand, unless nothing real is that large."""

    def __init__(self, rows: list[list[str]], columns: dict[str, int], units: dict[str, float]):
        self.beside: set[str] = set()  # columns with a unit beside a number that differs from the title's
        cells = {k: [p[0].lstrip("+-") for r in rows if 0 <= c < len(r) and (p := split_number(r[c]))] for k, c in columns.items()}
        every = [x for v in cells.values() for x in v]
        largest = lambda k: max((float(x.replace(",", "")) for x in cells[k] if "," in x and _GROUP.fullmatch(x)), default=0.0) * units.get(k, 1)
        last = lambda x: next((c for c in reversed(x) if c in ".,"), "")
        shows = lambda mark: any(last(x) == mark and (len(set(re.sub(r"[^.,]", "", x))) == 2 or (x.count(mark) == 1 and not _GROUP.fullmatch(x))) for x in every)
        comma = shows(",") or any(largest(k) > _LARGEST[k] for k in cells)
        point = shows(".")
        self.thousands: dict[str, str] = {}
        self.guessed = ""  # a number read without a hint from the others
        for k, v in cells.items():
            if largest(k):
                # A plot with trees in it is not 1 m² in size, whatever the other columns say.
                small = k == "size" and largest(k) <= _LARGEST[k] and largest(k) / 1000 < SMALLEST_PLOT
                if small or (point and not comma) or (point == comma and largest(k) <= _LARGEST[k]):
                    self.thousands[k] = ","
                    if not point or comma:
                        self.guessed = self.guessed or next(x for x in v if "," in x and _GROUP.fullmatch(x))
            if comma and not point and any("." in x for x in v):
                self.thousands[k] = "."

    def read(self, s: str | None, kind: str, factor: float) -> float | None:
        """A cell in the unit used here; None when it holds no number. A unit beside the number goes before the title's."""
        if s is None or not (parts := split_number(s)):
            return None
        v = to_number(parts[0], self.thousands.get(kind, ""))
        if v is None:
            return None
        rest = parts[1]
        side = {'"': "in", "″": "in", "'": "ft", "′": "ft"}.get(rest) or " ".join(w for w in words(rest) if w not in ("est", "estimated", "approx"))
        if kind == "size" and (m := re.fullmatch(r"(?:m\s*)?[x×*]\s*(\d+(?:\.\d+)?)\s*(?:m)?", rest, re.I)):
            return v * float(m[1])  # 20 x 20 m
        if not side:
            return v * factor if not re.search(r"[^\s()*?†‡.]", rest) or words(rest) else None
        unit = UNITS.get(kind, {}).get(side)
        if unit is None:
            return None
        if unit[0] != factor:
            self.beside.add(kind)
        return v * unit[0]


# ── Living or dead ───────────────────────────────────────────────────────────

_DEAD = set("dead died stump stumps snag snags killed deadwood mort morte muerto muerta morto morta".split())
_LIVE = set("live living alive healthy unhealthy good fair poor bad moderate medium normal ok okay excellent average damaged diseased sick infected infested injured leaning broken stressed declining dying vivo viva vivant vivante".split())
_GONE = {"cut", "cut down", "felled", "logged", "harvested", "removed", "missing", "not found", "lost", "gone", "no longer alive"}


def status_rank(title: str) -> tuple[int, str] | None:
    """How well a title says which trees live, and how its values are to be read: "status", "alive" or "dead" (yes or no), or "rating"."""
    w = words(title)
    s = set(w)
    if ({"live", "alive", "living"} & s and "dead" in s) or w in (["l", "d"], ["d", "l"], ["a", "d"], ["d", "a"]):
        return 0, "status"
    if (_ABOUT - {"class", "type"}) & s or {"conservation", "iucn", "protection", "legal", "light", "site", "soil", "crown", "plot", "forest"} & s:
        return None
    if {"health", "condition"} & s and ({"health", "condition"} & {w[0], w[-1]} or w[0] == "health"):
        return 3 if "condition" in s else 4, "rating"
    if w[:1] == ["status"] or (s <= {"status", "tree", "stem", "vital", "life", "mortality", "survival", "code", "live", "living", "alive"} and "status" in s):
        return 1, "status"
    if {"alive", "living", "live"} & s and s <= {"alive", "living", "live", "is", "tree", "still"}:
        return 2, "alive"
    return (2, "dead") if {"dead", "mortality"} & s and s <= {"dead", "mortality", "is", "tree"} else None


def alive(value: str, kind: str) -> bool | None:
    """Whether a tree lives by its status; None when the value does not say."""
    v = re.sub(r"dead[\s-]*(?:top|topped|branch|branches|crown|limb|limbs)\b", "", value.strip().lower()).strip(" ()-–—.,;?")
    if blank(v):
        return True
    yes = {"yes": True, "y": True, "true": True, "1": True, "x": True, "no": False, "n": False, "false": False, "0": False}
    if kind in ("alive", "dead") and v in yes:
        return yes[v] == (kind == "alive")
    if re.match(r"not (?:alive|living|live)\b", v) or v in _GONE:
        return False
    if re.match(r"not dead\b", v):
        return True
    w = re.findall(r"[^\W\d_]+", v)
    first = next((x for x in w if x in _DEAD or x in _LIVE), None)
    if first:
        return first in _LIVE
    if kind == "rating":
        return True if v in ("l", "a", "h", "g", "f", "p") else None
    return {"l": True, "a": True, "1": True, "d": False, "0": False}.get(v)


# ── Rows that are no trees ───────────────────────────────────────────────────

_TOTAL = re.compile(r"(?:grand |sub[- ]?)?totals?\b.*|.*\btotals?|(?:mean|average|avg|sum)\b.*|(?:max|min|maximum|minimum|median|sd|se|cv|std\.?(?: ?dev\.?)?|standard (?:deviation|error))\.?", re.I | re.S)


def _is_header(row: list[str]) -> bool:
    """A row of titles with a diameter or girth. Short titles such as D count only beside others, as "D" can also mark a dead tree."""
    if any(split_number(c) and not split_number(c)[1] for c in row):  # type: ignore[index]
        return False
    ranks = [r for c in row if (r := diameter_rank(c)) is not None] + [r for c in row if (r := girth_rank(c)) is not None]
    return bool(ranks) and (min(ranks) < 4 or len(row) == 1 or sum(1 for c in row if c.strip()) > 1)


is_inventory_header = _is_header


def find_header(rows: list[list[str]]) -> tuple[int, bool]:
    """The row with the titles, and whether numbers stand under its diameter or girth: a sentence above the table can begin with
    DBH too. −1 when no row has such a title."""
    found = [i for i, r in enumerate(rows) if _is_header(r)]
    for i, end in zip(found, [*found[1:], len(rows)], strict=False):
        cols = [c for c, t in enumerate(rows[i]) if diameter_rank(t) is not None or girth_rank(t) is not None]
        if any(c < len(r) and split_number(r[c]) for r in rows[i + 1 : end] for c in cols):
            return i, True
    return (found[0] if found else -1), False


def _units_row(row: list[str], col: dict[str, int]) -> bool:
    filled = [(i, c) for i, c in enumerate(row) if not blank(c)]
    kinds = {i: k for k, i in col.items() if k in BASE}
    return any(i in kinds and " ".join(words(c)) in UNITS[kinds[i]] for i, c in filled) and not any(split_number(c) for _, c in filled)


def _numbers_rows(values: list[tuple[str, float | None]]) -> bool:
    """Whether the (plot, value) pairs number the rows: each value is one more than the last, or starts again at 1 in a new plot."""
    followed = False
    for (p, a), (q, b) in itertools.pairwise(values):
        if a is None or b is None or not (b == a + 1 or (q != p and b == 1)):
            return False
        followed = followed or b == a + 1
    return followed and len(values) >= 3


def _s(n: int, one: str = "", many: str = "s") -> str:
    return one if n == 1 else many


def _list(names: list[str], most: int = 5) -> str:
    return ", ".join(f"“{x}”" for x in names[:most]) + (" …" if len(names) > most else "")


# ── The whole table ──────────────────────────────────────────────────────────


def _rows(table: str | list[list[str]]) -> list[list[str]]:
    return list(csv.reader(io.StringIO(table.lstrip("\ufeff")))) if isinstance(table, str) else table


def parse_inventory(table: str | list[list[str]], filename: str) -> dict:
    """A tree inventory from CSV text, or from the rows `table.text_tables` read from any delimited file or workbook."""
    rows = _rows(table)
    hi, _ = find_header(rows)
    if hi < 0:
        raise ValueError(f"{filename} has no DBH or girth (GBH) column. Add a column named DBH (cm) or GBH (cm).")
    header = [c.strip()[:200] for c in rows[hi]]
    is_fc = "DBH_MeasHt" in header and "Survey" in header and "Q#" in header
    body: list[list[str]] = []
    for r in rows[hi + 1 :]:
        cells = [c for c in r if c.strip()]
        if not cells:
            if is_fc:
                break  # Forest-Capture puts transect/point tables after a blank row
            continue
        if cells[0].strip().startswith("---") and len(cells) == 1 and re.search(r"\w", cells[0]):
            break  # "--- TRANSECT DATA ---"
        if not all(blank(c) for c in cells):
            body.append(r)
    warnings: list[str] = []
    cell = lambda r, c: r[c].strip() if 0 <= c < len(r) else ""
    filled = [any(not blank(cell(r, i)) for r in body) for i in range(len(header))]

    def pick(rank: Callable[[str], float | None]) -> int:
        """The column with the best title; one that is never filled in comes last."""
        found = [(not filled[i], k, i) for i, x in enumerate(header) if (k := rank(x)) is not None]
        return min(found)[2] if found else -1

    def latest(rank: Callable[[str], float | None]) -> int:
        """Of columns for different years, as "DBH 2018" and "DBH 2023", the last one that is filled in."""
        years = [(y, i) for i, x in enumerate(header) if filled[i] and rank(x) is not None and (y := _year(words(x)))]
        plain = pick(rank)
        return max(years)[1] if len(years) > 1 and (plain < 0 or _year(words(header[plain]))) else plain

    col = {"dbh": latest(diameter_rank), "gbh": latest(girth_rank), "height": latest(height_rank), "size": pick(size_rank), "species": pick(species_rank),
           "count": count_column(header), "density": pick(density_rank), "id": pick(_tree_id_rank),
           "measHt": next((i for i, x in enumerate(header) if _measured_at(x)), -1)}
    y = _year(words(header[col["dbh"]])) if col["dbh"] >= 0 else None
    if y and (same := [i for i, x in enumerate(header) if filled[i] and height_rank(x) is not None and _year(words(x)) == y]):
        col["height"] = same[0]
    status = min(((not filled[i], *how, i) for i, x in enumerate(header) if (how := status_rank(x))), default=None)
    status_col, status_kind = (status[3], status[2]) if status else (-1, "status")
    genus = _genus_column(header)
    epithet = next((i for i, x in enumerate(header) if "epithet" in words(x)), -1)
    if genus >= 0 and epithet >= 0:
        col["species"] = epithet

    # Units: from a row under the titles, else from the titles.
    titles = list(header)
    if body and _units_row(body[0], col):
        titles = [f"{t} ({u})" if (u := cell(body[0], i)) and not blank(u) else t for i, t in enumerate(header)]
        body = body[1:]
    factor = {k: 1.0 for k in UNITS}
    for k in BASE:
        if col[k] >= 0 and (unit := title_unit(titles[col[k]], k)):
            factor[k] = unit[0]
            if unit[0] != 1:
                warnings.append(f"“{titles[col[k]]}” was read as {unit[1]} and converted to {BASE[k]}.")
    numbers = Numbers(body, {k: col[k] for k in (*BASE, "count") if col[k] >= 0}, factor)
    measure = lambda r, k: numbers.read(cell(r, col[k]), k, factor.get(k, 1.0)) if col[k] >= 0 and not blank(cell(r, col[k])) else None

    # Totals and means under the trees: named in the first filled cell, or under the species, the tree or the plot.
    levels = [0 if is_fc else plot_level(x) for x in header]
    named = [i for i in range(len(header)) if i in (col["species"], col["id"], genus) or levels[i]]
    people = [bool({"observer", "surveyor", "recorder", "investigator", "crew", "team"} & set(words(x))) for x in header]

    def total_label(r: list[str]) -> str:
        first = next((i for i, c in enumerate(r) if c.strip()), -1)
        for i in dict.fromkeys([first, *named]):
            if 0 <= i < len(header) and not people[i] and not split_number(cell(r, i)) and _TOTAL.fullmatch(cell(r, i)):
                return cell(r, i)
        return ""

    if not is_fc:
        labels = [total_label(r) for r in body]
        if any(labels):
            body = [r for r, x in zip(body, labels, strict=True) if not x]
            n = sum(1 for x in labels if x)
            warnings.append(f"{n} row{_s(n)} with totals or means {_s(n, 'was', 'were')} left out: {_list(sorted({x for x in labels if x}))}.")
    if not body:
        raise ValueError(f"{filename} has a header but no tree rows.")

    plots, plot_cols = _plots(header, body, cell, levels, col, is_fc, warnings)

    # The state of each tree.
    unknown: list[str] = []
    codes: set[str] = set()

    def state(r: list[str]) -> str:
        v = cell(r, status_col)
        a = alive(v, status_kind)
        if re.fullmatch(r"\d+", v) and status_kind == "status":
            codes.add(v)
            return "live" if a else "dead"
        if a is None:
            unknown.append(v)
        return "dead" if a is False else "live"

    trees: list[dict[str, Any]] = []
    counted: list[tuple[str, float | None]] = []  # the plot and the number in the count column of each row
    bad_heights: list[str] = []
    bad_sizes: list[str] = []
    gbh_used = 0
    for r, plot in zip(body, plots, strict=True):
        dbh_raw, gbh_raw = measure(r, "dbh"), measure(r, "gbh")
        # Text or a negative number where a diameter was typed is an entry error; 0 or blank means not measured (seedlings).
        entered = any(col[k] >= 0 and not blank(cell(r, col[k])) and (v is None or v < 0) for k, v in (("dbh", dbh_raw), ("gbh", gbh_raw)))
        dbh = dbh_raw if dbh_raw and dbh_raw > 0 else None
        src = "DBH" if dbh else None
        if not dbh and gbh_raw and gbh_raw > 0:
            dbh, src = gbh_raw / math.pi, "GBH"
            gbh_used += 1
        h, size = measure(r, "height"), measure(r, "size")
        if col["height"] >= 0 and not blank(cell(r, col["height"])) and (h is None or h < 0):
            bad_heights.append(cell(r, col["height"]))
        if col["size"] >= 0 and not blank(cell(r, col["size"])) and size is None:
            bad_sizes.append(cell(r, col["size"]))
        count = measure(r, "count")
        counted.append((plot, count))
        species = cell(r, col["species"]) if col["species"] >= 0 else ""
        at = measure(r, "measHt") if col["measHt"] >= 0 else None
        if at is not None and at > 20:
            at /= 100  # centimetres
        trees.append({
            "plot": plot, "plotAreaM2": size if size and size > 0 else 0, "species": (joined_name(cell(r, genus), species) if genus >= 0 else species) or "Unidentified", "dbh": dbh, "dbhFrom": src,
            "height": h if h and h > 0 else None, "status": state(r) if status_col >= 0 else "live", "count": 1 if is_fc and dbh else (round(count) if count and count > 0 else 1),
            "measHeight": at, "dbhBad": dbh is None and entered, "density": measure(r, "density"),
        })
    if col["count"] >= 0 and not is_fc:
        _counts(header[col["count"]], trees, counted, warnings)
    if not is_fc:
        trees = _last_survey(header, body, cell, trees, col["id"], filled, warnings)
    # A size written once counts for the whole plot.
    sizes: dict[str, float] = {}
    for t in trees:
        if t["plotAreaM2"] > 0:
            sizes.setdefault(t["plot"], t["plotAreaM2"])
    for t in trees:
        t["plotAreaM2"] = t["plotAreaM2"] or sizes.get(t["plot"], 0)

    if numbers.guessed:
        warnings.append(f"“{numbers.guessed}” was read as {numbers.guessed.replace(',', '')}: the comma was taken as a mark between thousands.")
    if numbers.beside:
        warnings.append(f"Some values under {_list([header[col[k]] for k in sorted(numbers.beside) if k in col])} have a unit of their own beside the number, which was used for them.")
    if gbh_used:
        warnings.append(f"{gbh_used} row{_s(gbh_used)} had girth only; DBH = GBH / π.")
    if bad_heights:
        n = len(bad_heights)
        warnings.append(f"{n} height{_s(n)} {_s(n, 'is', 'are')} not a number ({_list(list(dict.fromkeys(bad_heights)), 3)}) and {_s(n, 'was', 'were')} treated as not measured.")
    if bad_sizes:
        warnings.append(f"“{header[col['size']]}” holds sizes that could not be read ({_list(list(dict.fromkeys(bad_sizes)), 3)}). Write them as numbers in square metres.")
    parts = [x for i, x in enumerate(header) if filled[i] and _height_of_a_part(x)]
    if col["height"] < 0:
        warnings.append("No height column was found." + (f" {_list(parts)} {_s(len(parts), 'is', 'are')} not the height of the whole tree and {_s(len(parts), 'was', 'were')} not used." if parts else ""))
    _other_diameters(header, col, filled, is_fc, warnings)
    if status_col >= 0:
        title = header[status_col]
        others = sorted(codes - {"1", "0"})
        if codes:
            warnings.append(f"The numbers under “{title}” were read as 1 = live, 0 = dead" + (f"; {_list(others)} {_s(len(others), 'was', 'were')} taken as not living, because the file does not say what "
                            f"{_s(len(others), 'it means', 'they mean')}" if others else "") + ".")
        if unknown:
            seen = list(dict.fromkeys(unknown))
            what = "holds numbers that do not say which trees are dead" if all(re.fullmatch(r"[\d.,]+", x) for x in seen) else f"holds {_list(seen)}, which does not say whether a tree lives"
            warnings.append(f"“{title}” {what}: {len(unknown)} row{_s(len(unknown))} counted as live trees. Use live and dead to leave the dead ones out.")
    _check_densities(header, col, trees, is_fc, warnings)
    return {"filename": filename, "format": "Forest-Capture" if is_fc else "Generic", "trees": trees, "warnings": warnings, "plotColumns": plot_cols,
            "densityColumn": header[col["density"]] if col["density"] >= 0 and any(t["density"] for t in trees) else None}


def _plots(header: list[str], body: list[list[str]], cell: Callable, levels: list[int], col: dict[str, int], is_fc: bool, warnings: list[str]) -> tuple[list[str], list[str]]:
    """The plot of every row and the titles that tell the plots apart. The same number at another site, or a quadrat number used again
    in the next plot, is another plot; a name written only in a plot's first row holds for the rows below it."""
    if is_fc:
        used = [header.index("Survey"), header.index("Q#")]
        return [" · ".join(x for i in used if (x := cell(r, i))) or "All trees" for r in body], [header[i] for i in used]
    n = len(body)
    has = lambda i: any(not blank(cell(r, i)) for r in body)
    by = {lv: [i for i, k in enumerate(levels) if k == lv and has(i)] for lv in (1, 2, 3)}
    years = [i for i in by[1] if words(header[i]) == ["survey"] and all(blank(v) or _YEAR.fullmatch(v) for v in (cell(r, i) for r in body))]
    by[1] = [i for i in by[1] if i not in years]  # "Survey" 2018 and 2023: a time, not a place
    weak = [i for i in by[1] if not _SITE & set(words(header[i]))]
    strong = [i for i in by[1] if i not in weak]
    # Exact titles first: "Plot" before "Inventory plot".
    best = lambda found: [min(found, key=lambda i: (len(words(header[i])), i))] if found else []
    plot, fine = best(by[2]), best(by[3])
    if fine and plot and col["size"] >= 0 and _level_named(words(header[col["size"]])) == 2:
        fine = []  # "Plot size" is the size of the plot, not of its quadrats
    grid: dict[int, list[str]] = {}
    filled_down: set[int] = set()
    for i in sorted({*strong, *weak, *plot, *fine}, key=lambda i: (levels[i], i)):
        above, out = "", []
        for j, r in enumerate(body):
            v = cell(r, i)
            if (blank(v) and v.lower() not in ("na",)) or v in ('"', "''", "〃"):
                # Nothing is carried over from another site.
                if above and not any(levels[c] < levels[i] and j and grid[c][j] != grid[c][j - 1] for c in grid):
                    filled_down.add(j)
                    v = above
                else:
                    v = ""
            above = v or above
            out.append(v)
        grid[i] = out
    unit = [*plot, *fine]
    label = lambda cols: [" · ".join(x for c in cols if (x := grid[c][j])) for j in range(n)]
    if not unit:
        strong = [i for i in strong if len(set(grid[i])) < n or n < 5]  # a name of its own in every row is no plot
        cols = strong
    else:
        base = label(unit)
        splits = lambda i: any(base[j] == base[j - 1] and grid[i][j] != grid[i][j - 1] for j in range(1, n))
        again = [i for i in weak if splits(i)]
        if again:
            warnings.append(f"{_list([header[i] for i in again])} {_s(len(again), 'changes', 'change')} between rows of the same plot and {_s(len(again), 'was', 'were')} not used to tell plots apart. "
                            "If the same plot number stands for several plots, give each its own name.")
        cols = [*strong, *(i for i in weak if i not in again)]
        finer = len(set(base))
        cols = [*(sorted(cols) if len(set(label([*sorted(cols), *unit]))) > finer else []), *unit]
    out = label(cols)
    if cols and filled_down:
        k = len(filled_down)
        warnings.append(f"{k} row{_s(k)} without a plot name {_s(k, 'was', 'were')} read as part of the plot named above {_s(k, 'it', 'them')}.")
    if len(cols) > 1:
        names = [f"“{header[c]}”" for c in cols]
        warnings.append(f"Plots are told apart by {', '.join(names[:-1])} and {names[-1]}: {len(set(out))} plots.")
    if not cols and weak:
        warnings.append(f"No plot column was found. If {' or '.join(f'“{header[i]}”' for i in weak[:3])} tells the plots apart, name that column Plot.")
    return [x or "All trees" for x in out], [header[c] for c in cols]


def _counts(title: str, trees: list[dict], counted: list[tuple[str, float | None]], warnings: list[str]) -> None:
    measured = [t for t in trees if t["dbh"]]
    values = [c for _, c in counted if c is not None]
    if words(title) in (["n"], ["trees"], ["stems"], ["individuals"]) and _numbers_rows(counted):
        why = f"“{title}” numbers the rows (1, 2, 3 …), so every row was read as one tree. If it holds the number of stems, name the column Count."
    elif values and not any(values):
        why = f"“{title}” holds 0 in every row and was not used: every row was read as one tree."
    elif any(not c.is_integer() for c in values):
        why = f"“{title}” holds fractions, which are no numbers of trees: every row was read as one tree."
    else:
        zero = sum(1 for c in values if c == 0)
        for t, (_, c) in zip(trees, counted, strict=True):
            t["count"] = 0 if c == 0 else t["count"]
        if zero:
            warnings.append(f"{zero} row{_s(zero)} with a count of 0 {_s(zero, 'was', 'were')} read as no tree.")
        stems = sum(t["count"] for t in measured)
        if stems != len(measured):
            warnings.append(f"“{title}” was read as the number of stems in each row: {stems} stems in {len(measured)} rows with a diameter. "
                            "If it holds something else, such as tree numbers, rename or remove that column.")
        return
    for t in trees:
        t["count"] = 1
    warnings.append(why)


#: Measurements this many days apart belong to different surveys of a plot.
SURVEY_GAP = 30


def _last_survey(header: list[str], body: list[list[str]], cell: Callable, trees: list[dict], id_col: int, filled: list[bool], warnings: list[str]) -> list[dict]:
    """Of plots that were measured more than once, the trees of the last survey. That it is the same trees must show in their
    numbers, species and diameters; otherwise all rows stay, with a note."""
    found = [(k, i) for i, x in enumerate(header) if filled[i] and (k := _survey_time(x) or ("census" if words(x) == ["survey"] else ""))]
    found = [(k, i) for k, i in found if words(header[i]) != ["survey"] or all(blank(cell(r, i)) or _YEAR.fullmatch(cell(r, i)) for r in body)]
    drop: set[int] = set()
    for kind, i in sorted(found):
        when: list[float | None] = []
        for r in body:
            v = cell(r, i)
            d = parse_date_cell(v) if kind == "date" else None
            year = _YEAR.search(v)
            when.append(float((d.date() if isinstance(d, datetime) else d).toordinal()) if isinstance(d, date) else float(year[0]) * 365.25 if kind == "date" and year else
                        number(v) if kind == "census" and number(v) is not None else float(year[0]) if kind == "census" and year else None)
        plots: dict[str, dict[float, list[int]]] = {}
        for j, t in enumerate(trees):
            if (w := when[j]) is not None:
                plots.setdefault(t["plot"], {}).setdefault(w, []).append(j)
        kept: set[str] = set()
        several = False
        for times in plots.values():
            surveys: list[list[int]] = []
            last = -math.inf
            for w in sorted(times):
                if surveys and kind == "date" and w - last <= SURVEY_GAP:
                    surveys[-1] += times[w]
                else:
                    surveys.append(list(times[w]))
                last = w
            if len(surveys) < 2:
                continue
            if id_col >= 0 and _same_trees(surveys, [cell(r, id_col) for r in body], trees):
                drop |= {j for s in surveys[:-1] for j in s}
                kept.add(cell(body[surveys[-1][0]], i))
            elif kind == "census":
                several = True
        if kept:
            warnings.append(f"“{header[i]}” shows that trees were measured more than once: only the last survey of each plot was used ({', '.join(sorted(kept)[:4])}).")
        if several:
            warnings.append(f"“{header[i]}” has more than one value within a plot, and those rows were added together. If the same trees were measured each time, keep only one survey.")
        if drop or several:
            break
    return [t for j, t in enumerate(trees) if j not in drop]


def _same_trees(surveys: list[list[int]], ids: list[str], trees: list[dict]) -> bool:
    last = {ids[j].lower(): trees[j] for j in surveys[-1] if not blank(ids[j])}
    for s in surveys[:-1]:
        before = {ids[j].lower(): trees[j] for j in s if not blank(ids[j])}
        both = [(before[k], last[k]) for k in before if k in last]
        if len(both) < 2 or len(both) * 2 < min(len(before), len(last)):
            return False
        ratios = sorted(abs(math.log(a["dbh"] / b["dbh"])) for a, b in both if a["dbh"] and b["dbh"])
        if sum(a["species"] == b["species"] for a, b in both) < 0.8 * len(both) or not ratios or ratios[len(ratios) // 2] > 0.3:
            return False
    return True


def _other_diameters(header: list[str], col: dict[str, int], filled: list[bool], is_fc: bool, warnings: list[str]) -> None:
    c = col["dbh"]
    if is_fc or c < 0:
        return
    others = [x for i, x in enumerate(header) if i != c and filled[i] and (k := diameter_rank(x)) is not None and k < 6]
    if others and _year(words(header[c])) and all(_year(words(x)) for x in others):
        warnings.append(f"{_list([*others, header[c]])} are diameters of different years: only the last, “{header[c]}”, was used.")
    elif others:
        warnings.append(f"{_list(others)} also {_s(len(others), 'holds', 'hold')} diameters and {_s(len(others), 'was', 'were')} not used; “{header[c]}” was. "
                        "Give a second stem of the same tree a row of its own.")


DENSITY_RANGE = (0.08, 1.5)  # g/cm³


def _check_densities(header: list[str], col: dict[str, int], trees: list[dict], is_fc: bool, warnings: list[str]) -> None:
    if col["density"] >= 0:
        bad = [t for t in trees if t["density"] is not None and not DENSITY_RANGE[0] <= t["density"] <= DENSITY_RANGE[1]]
        for t in bad:
            t["density"] = None
        if bad:
            warnings.append(f"{len(bad)} row{_s(len(bad))} under “{header[col['density']]}” {_s(len(bad), 'has', 'have')} no wood density between {DENSITY_RANGE[0]:g} and {DENSITY_RANGE[1]:g} g/cm³; "
                            "the wood density of the species or the preset one was used there.")
    elif not is_fc and (bare := [x for x in header if words(x) == ["density"]]):
        warnings.append(f"“{bare[0]}” was not used: it does not say what it is the density of. If it is the wood density in g/cm³, name it Wood density.")
