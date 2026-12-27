"""Land survey: measures boundaries, traverses and points; can become the analysis boundary."""

from __future__ import annotations

from datetime import UTC, date, datetime

from ...processing.survey import add_nearest_place, boundary_from_survey, elevation_profile, measure_survey, parse_start, parse_survey_file, survey_markdown
from .. import tool
from ..common import clean, geojson, number
from ..context import ToolContext, ToolError


def _wmm(lat: float, lon: float, on: date, required: bool = True) -> dict | None:
    """The World Magnetic Model declination, or None (a ToolError when required) outside the model's years."""
    from ...services.geomag import declination

    d = declination(lat, lon, on)
    if d["declination"] is None:
        if required:
            raise ToolError(f"{d['reason']} Magnetic bearings need it.")
        return None
    return d


@tool("survey")
def run(ctx: ToolContext, inputs: dict, params: dict) -> dict:
    decl = None if params.get("declination") in (None, "") else number(params, "declination", 0, -90, 90, "Declination must be between −90° and 90° (east positive).")
    try:
        on = date.fromisoformat(str(params["surveyDate"])) if params.get("surveyDate") else datetime.now(UTC).date()
    except ValueError:
        raise ToolError("The survey date must be a date such as 2026-03-14.") from None
    auto: dict | None = None  # the World Magnetic Model declination, when none was entered
    if params.get("geojson"):
        fc = geojson(params["geojson"], "The drawn boundary is not valid GeoJSON.")
        name, fmt_name = str(params.get("name") or "Drawn boundary"), "Drawn on map"
        warnings: list[str] = []
    else:
        f = ctx.file(inputs.get("file"))
        if f is None:
            raise ToolError("Choose a GeoJSON, KML, KMZ, GPX, GeoPackage, CSV, Excel or zipped shapefile, or draw a boundary on the map.")
        traverse: dict = {}
        bearings_magnetic = bool(params.get("magneticBearings"))
        if bearings_magnetic and decl is None:
            origin = parse_start(str(params.get("start") or ""))
            if origin is None:
                raise ToolError("Magnetic bearings need the traverse start point (latitude, longitude) to work out the declination there.")
            auto = _wmm(origin[1], origin[0], on)
            decl = auto["declination"]
        fc, fmt_name, warnings = parse_survey_file(f.path, f.name, bool(params.get("closeRing", True)), str(params.get("crs") or "") or None,
                                                   str(params.get("start") or "") or None, decl if bearings_magnetic else None, traverse)
        name = f.name
    r = measure_survey(name, fmt_name, fc, warnings)
    if params.get("geojson") is None and traverse:
        r["traverse"] = traverse
    if decl is None and r["features"]:
        lat, lon = r["features"][0]["centroid"]
        auto = _wmm(lat, lon, on, required=False)
        decl = auto["declination"] if auto else None
    if auto:
        r["declination"] = auto
    add_nearest_place(r)
    for feat in r["features"]:
        feat["profile"] = elevation_profile(feat)
    url = ctx.json(f"{name.rsplit('.', 1)[0]}_measured.geojson", fc)
    return clean({
        "tool": "survey", "name": name, "markdown": survey_markdown(r, decl), "survey": r, "boundary": boundary_from_survey(r),
        "map": {"bounds": r["bounds"], "geojson": fc},
        "downloads": [ctx.download("Download as GeoJSON", f"{name.rsplit('.', 1)[0]}.geojson", url, "application/geo+json")],
    })
