"""Land survey: measures boundaries, traverses and points; can become the analysis boundary."""

from __future__ import annotations

from ..processing.survey import add_nearest_place, boundary_from_survey, elevation_profile, measure_survey, parse_survey_file, survey_markdown
from . import tool
from .common import clean
from .context import ToolContext, ToolError


@tool("survey")
def run(ctx: ToolContext, inputs: dict, params: dict) -> dict:
    decl = params.get("declination")
    decl = None if decl is None or decl == "" else float(decl)
    if decl is not None and not -90 <= decl <= 90:
        raise ToolError("Declination must be between −90° and 90° (east positive).")
    if params.get("geojson"):
        fc = params["geojson"]
        name, fmt_name = params.get("name") or "Drawn boundary", "Drawn on map"
        warnings: list[str] = []
    else:
        f = ctx.file(inputs.get("file"))
        if f is None:
            raise ToolError("Choose a GeoJSON, KML, GPX, CSV or zipped shapefile, or draw a boundary on the map.")
        traverse: dict = {}
        bearings_magnetic = bool(params.get("magneticBearings"))
        if bearings_magnetic and decl is None:
            raise ToolError("Magnetic bearings need the declination: enter it, or untick “Bearings are magnetic”.")
        fc, fmt_name, warnings = parse_survey_file(f.path, f.name, bool(params.get("closeRing", True)), str(params.get("crs") or "") or None,
                                                   str(params.get("start") or "") or None, decl if bearings_magnetic else None, traverse)
        name = f.name
    r = measure_survey(name, fmt_name, fc, warnings)
    if params.get("geojson") is None and traverse:
        r["traverse"] = traverse
    add_nearest_place(r)
    for feat in r["features"]:
        feat["profile"] = elevation_profile(feat)
    url = ctx.json(f"{name.rsplit('.', 1)[0]}_measured.geojson", fc)
    return clean({
        "tool": "survey", "name": name, "markdown": survey_markdown(r, decl), "survey": r, "boundary": boundary_from_survey(r),
        "map": {"bounds": r["bounds"], "geojson": fc},
        "downloads": [ctx.download("Download as GeoJSON", f"{name.rsplit('.', 1)[0]}.geojson", url, "application/geo+json")],
    })
