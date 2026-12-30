"""Which class a number falls in, for questions such as "is a slope of 18° steep?".

The class comes from the same tables the tools use, so the assistant and a report cannot disagree, and no AI model has to
compare numbers (small ones often pick the wrong range). A question is only answered here when it names one scale TerraX
knows and holds exactly one number that can be a value on it; anything else is left to the rest of the assistant.
"""

from __future__ import annotations

import math
import re

_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:,\d{3})+(?:\.\d+)?(?![\w.]*\d)|(?<![\w.])-?\d*\.?\d+")
#: Questions about a change, a limit or a range are not about one value.
_NOT_A_VALUE = re.compile(r"\b(thresholds?|limit|drop\w*|fell|fall\w*|rose|ris(e|es|en|ing)|decreas\w*|increas\w*|chang\w*|differ\w*|between|compar\w*|since|until|top|"
                          r"loss|gain|trends?|class \d|from [\d.]+ to|at least|more than|less than|above|below|over|under)\b|[<>≤≥]")
#: Words that may follow the number directly; another word there means that it counts something ("5 plots").
_MAY_FOLLOW = set("a an the is are was in on at of for to per and or but so too as good bad high low ok okay normal mean means value index slope steep steepness "
                  "today yesterday now currently daily rain rainfall soil moisture ndvi evi spi dnbr kp dangerous safe dry wet healthy considered classed classified "
                  "significant one day what which how does do it this that my here hill mountain land ground degree degrees deg".split())
_PERIOD = re.compile(r"\b(months?|monthly|years?|yearly|annual(ly)?|weeks?|weekly|hour(s|ly)?|seasons?|seasonal|monsoon|decades?)\b")

Answer = tuple[str, str]  # the text and the help topic it belongs to


def _num(v: float) -> str:
    return f"{v:g}".replace("-", "−")


def _label(label: str) -> str:
    """'Steep (15–30°)' → '**steep** (15–30°)'."""
    name, _, limits = label.partition(" (")
    name = name if re.match(r"G\d", name) else name[0].lower() + name[1:]
    return f"**{name}**" + (f" ({limits}" if limits else "")


def _pick(table: list[tuple[float, str]], v: float) -> str:
    return next(label for up, label in table if v < up)


def _slope(v: float, unit: str, q: str) -> Answer | None:
    from ..processing.terrain import SLOPE_CLASSES

    if unit in ("%", "percent"):
        if not 0 <= v <= 1000:
            return None
        deg = math.degrees(math.atan(v / 100))
        lead = f"A {_num(v)} % slope is {deg:.1f}° (the arctangent of rise over run), which is"
    elif 0 <= v <= 90:
        deg, lead = v, f"A slope of {_num(v)}° is"
    else:
        return None
    # Rounded, since tan 45° and its inverse are not exact in floating point.
    return f"{lead} {_label(_pick([(c['upTo'], c['label']) for c in SLOPE_CLASSES], round(deg, 9)))} in TerraX’s slope classes.", "slopeclass"


def _rain(v: float, unit: str, q: str) -> Answer | None:
    from ..processing.metrics import PROFILES

    factor = {"mm": 1.0, "millimetre": 1.0, "millimeter": 1.0, "cm": 10.0, "centimetre": 10.0, "centimeter": 10.0, "inch": 25.4}.get(re.sub(r"(es|s)$", "", unit) if unit != "inches" else "inch")
    if factor is None or v < 0:
        return None
    mm = round(v * factor, 6)
    if _PERIOD.search(q):
        return ("The IMD rainfall categories are for a 24-hour total only, so TerraX gives no class to an amount for another period. "
                "Upload the daily values in **Weather & climate** and every day gets its class."), "imd"
    shown = f"{_num(mm)} mm" + (f" ({_num(v)} {unit})" if factor != 1 else "")
    rainy = "It counts as a rainy day (2.5 mm or more)." if mm >= 2.5 else "It does not count as a rainy day (that takes 2.5 mm)."
    # The table's limits are to a tenth of a millimetre, as rain gauges are read.
    label = _pick([(up, name) for up, name, _ in PROFILES["precip"][3]], round(mm, 1))
    return f"As a 24-hour total, {shown} of rain is {_label(label)} in the India Meteorological Department’s categories. {rainy}", "imd"


def _spi(v: float, unit: str, q: str) -> Answer | None:
    from ..processing.climate import spi_class

    if unit or abs(v) > 6:
        return None
    return f"An SPI of {_num(v)} is **{spi_class(v).lower()}** (McKee et al. 1993).", "spi"


def _dnbr(v: float, unit: str, q: str) -> Answer | None:
    from ..tools.forest.forest import BURN_CLASSES

    if unit:
        return None
    shown = _num(v)
    if 10 <= abs(v) <= 2000:  # USGS products hold dNBR × 1000
        v /= 1000
        shown += f" (dNBR × 1000, as in USGS files: {_num(v)})"
    if abs(v) > 2:
        return "dNBR lies between −2 and 2, because it is the difference of two values between −1 and 1. Check how the file is scaled.", "nbr"
    return f"A dNBR of {shown} is {_label(_pick([(c['upTo'], c['label']) for c in BURN_CLASSES], v))} in the USGS classes TerraX uses.", "nbr"


def _kp(v: float, unit: str, q: str) -> Answer | None:
    from ..services.kp import describe_kp

    if unit:
        return None
    if not 0 <= v <= 9:
        return "Kp runs from 0 to 9, so that value cannot be a Kp index.", "kp"
    return f"A Kp of {_num(v)} is {_label(describe_kp(v))} on NOAA’s scale.", "kp"


def _hypsometric(v: float, unit: str, q: str) -> Answer | None:
    from ..processing.terrain import HYPSOMETRIC_CLASSES

    if unit:
        return None
    if not 0 <= v <= 1:
        return "The hypsometric integral lies between 0 and 1, because the mean elevation lies between the lowest and the highest.", "hypsometric"
    return f"A hypsometric integral of {_num(v)} suggests {_pick(HYPSOMETRIC_CLASSES, v)}. These limits are approximate.", "hypsometric"


def _vegetation(which: str, topic: str):
    def f(v: float, unit: str, q: str) -> Answer | None:
        from ..processing.metrics import PROFILES

        name, _, basis, table = PROFILES[which]
        if unit or (v == 2 and which == "evi") or (v == int(v) and 1900 <= v <= 2100):  # EVI2 is an index of its own, 2020 a year
            return None
        if abs(v) > 1:
            scaled = f" It may be stored × 10,000, as in many satellite files: that would be {_num(v / 10000)}." if 100 <= abs(v) <= 10000 else ""
            bounds = "lies" if which == "ndvi" else "of vegetation lies"
            return f"{name} {bounds} between −1 and 1 when it is computed from reflectance, so {_num(v)} is not a plain {name} value.{scaled}", topic
        return f"{'An' if name[0] in 'EN' else 'A'} {name} of {_num(v)} is {_label(_pick([(up, label) for up, label, _ in table], v))}. {basis}", topic

    return f


def _soil(v: float, unit: str, q: str) -> Answer | None:
    from ..processing.metrics import PROFILES

    _, _, basis, table = PROFILES["soilMoisture"]
    if unit not in ("", "%", "percent", "m3/m3", "m³/m³"):
        return None
    share = v / 100 if unit in ("%", "percent") or v > 1 else v
    if not 0 <= share <= 1:
        return None
    read = f" ({_num(v)} % by volume)" if share != v else ""
    return f"A soil moisture of {_num(round(share, 6))} m³/m³{read} is {_label(_pick([(up, label) for up, label, _ in table], share))}. {basis}", "soil"


def _p(v: float, unit: str, q: str) -> Answer | None:
    if unit or not 0 <= v <= 1:
        return None
    if v < 0.05:
        return f"With p = {_num(v)} the trend is **significant**: TerraX calls a trend significant when p is below 0.05.", "trend"
    return f"With p = {_num(v)} the trend is **not significant**: TerraX calls a trend significant only when p is below 0.05. That does not prove that there is no trend.", "trend"


#: Which scale a question is about, and how a value on it is classed.
_SCALES = [
    (re.compile(r"\bp\b(?! ?m)"), _p),
    (re.compile(r"\b(dnbr|burn severity)\b"), _dnbr),
    (re.compile(r"\bspi\b"), _spi),
    (re.compile(r"\b(kp|k index|planetary k)\b"), _kp),
    (re.compile(r"\bhypsometric\b"), _hypsometric),
    (re.compile(r"\bndvi\b"), _vegetation("ndvi", "ndvi")),
    (re.compile(r"\bevi\b"), _vegetation("evi", "evi")),
    (re.compile(r"\bsoil (moisture|water|wetness)\b"), _soil),
    (re.compile(r"\b(rain\w*|precipitation|downpour)\b"), _rain),
    (re.compile(r"\b(slopes?|steep\w*|gradient|incline)\b"), _slope),
]
_DEGREES_OF_LAND = re.compile(r"\b(build\w*|cultivat\w*|farm\w*|landslides?|hill\w*|terrac\w*)\b")
_UNIT = re.compile(r"\s*(%|percent|°|degrees?\b|deg\b|mm\b|millimet(?:er|re)s?\b|cm\b|centimet(?:er|re)s?\b|inch(?:es)?\b|m3/m3|m³/m³)")


def _prepare(question: str) -> str:
    q = re.sub(r"[−–—]", "-", question.lower())
    q = re.sub(r"(?<![\d.])(\d),(\d{1,2})(?!\d)", r"\1.\2", q)  # a decimal comma
    q = re.sub(r"\bkp(?=\d)", "kp ", q)
    q = re.sub(r"\bminus\s+(?=\d)", "-", q)
    q = re.sub(r"\b(sentinel|landsat|modis|mod|band)[- ]?\d+\b", " ", q)  # names, not values
    q = re.sub(r"\bk-index\b", "k index", q)
    q = re.sub(r"\bp[- ]value\b", "p", q)
    q = re.sub(r"\b(in |per |over |within |during )?(the last |last |a )?(24|twenty-?\s?four)[- ]?(hours?|hrs?|h)\b", " one day ", q)
    q = re.sub(r"\bspi-(?=\d+\.\d)", "spi -", q)  # "SPI-1.7" is a value ...
    return re.sub(r"\bspi[- ]?(1|3|6|12)\b(?!\.\d)", "spi", q)  # ... and "SPI-3" the 3-month index


def answer(question: str) -> Answer | None:
    """The class of the one value in the question, or None when it is not that kind of question."""
    q = _prepare(question)
    found = _NUMBER.findall(q)
    if len(found) != 1 or _NOT_A_VALUE.search(q):
        return None
    scales = [f for rx, f in _SCALES if rx.search(q)]
    m = _NUMBER.search(q)
    assert m is not None
    rest = q[m.end():]
    u = _UNIT.match(rest)
    unit = u.group(1) if u else ""
    if unit in ("°", "deg", "degree", "degrees"):
        if not scales and _DEGREES_OF_LAND.search(q):
            scales = [_slope]
        if scales != [_slope]:
            return None
        unit = "°"
    if len(scales) != 1 or (re.search(r"\b(sen|theil|kendall|dem|resolution|pixels?|per (year|decade|month)|(percent|%) of the)\b|% of the", q) and scales == [_slope]):
        return None
    after = re.match(r"\s*([a-z][a-z²³0-9]*)", rest[u.end():] if u else rest)
    if after and after.group(1) not in _MAY_FOLLOW:
        return None
    return scales[0](float(m.group(0).replace(",", "")), unit, q)
