"""Carbon & biomass from a tree inventory."""

from __future__ import annotations

from pathlib import Path

from ...processing.biomass import ROOT_SHOOT
from ...processing.table import text_rows, text_tables
from .. import tool
from ..common import clean, number
from ..context import ToolContext, ToolError
from .carbon import CHAVE2005, DEFAULT_PARAMS, carbon_markdown, compute_carbon, is_density_header, parse_density_table
from .inventory import find_header, is_inventory_header, parse_inventory


def _read(path: Path, name: str) -> dict:
    """The inventory of a file; of a workbook, the first worksheet with trees, and a note when others have trees too."""
    tables = text_tables(path, is_inventory_header)
    trees = [i for i, (_, rows) in enumerate(tables) if find_header(rows)[1]]
    at = trees[0] if trees else 0
    inv = parse_inventory(tables[at][1], name)
    others = [f"“{tables[i][0]}”" for i in trees[1:]]
    if others:
        inv["warnings"].append(f"Only the worksheet “{tables[at][0]}” was read. {', '.join(others[:5])}{' …' if len(others) > 5 else ''} also {'holds' if len(others) == 1 else 'hold'} a table with diameters or girths; "
                               "to count those trees, put them into one table with a Plot column.")
    elif at:
        inv["warnings"].append(f"The trees were read from the worksheet “{tables[at][0]}”; the first worksheet has none.")
    return inv


@tool("carbon")
def run(ctx: ToolContext, inputs: dict, params: dict) -> dict:
    f = ctx.file(inputs.get("file"))
    if f is None:
        raise ToolError("Choose a tree inventory (CSV or Excel).")
    if f.kind in ("raster", "image", "vector", "pointcloud", "archive"):
        raise ToolError(f"{f.name} is not a table. Choose a tree inventory saved as CSV or Excel (one row per tree, with a DBH or girth column).")
    inv = _read(f.path, f.name)
    p = {
        "defaultDensity": number(params, "defaultDensity", DEFAULT_PARAMS["defaultDensity"], 0.1, 1.5, "Wood density must be between 0.1 and 1.5 g/cm³."),
        "densities": {str(k): float(v) for k, v in (params.get("densities") or {}).items() if v not in (None, "")},
        "forestType": params.get("forestType") if params.get("forestType") in CHAVE2005 else "moist",
        "stressE": None if params.get("stressE") in (None, "") else number(params, "stressE", 0, -1, 2, "The environmental stress E must be between −1 and 2 (Chave et al. 2014)."),
        "rootShoot": params.get("rootShoot") if params.get("rootShoot") in [z["id"] for z in ROOT_SHOOT] else "trop-moist",
        "carbonFraction": number(params, "carbonFraction", 0.47, 0.3, 0.6, "The carbon fraction must be between 0.3 and 0.6."),
        "minDbh": number(params, "minDbh", 5, 0, 100, "The minimum DBH must be between 0 and 100 cm."),
        "plotAreaM2": number(params, "plotAreaM2", 0, 0, 1e7, "The plot size must be a positive number of square metres."),
    }
    if inputs.get("densityTable"):
        dt = ctx.file(inputs["densityTable"])
        try:
            p["densityTable"] = parse_density_table(text_rows(dt.path, is_density_header), dt.name)
        except ValueError as e:
            raise ToolError(str(e)) from None
    for sp, rho in p["densities"].items():
        if not 0.1 <= rho <= 1.5:
            raise ToolError(f"Wood density for {sp} must be between 0.1 and 1.5 g/cm³.")
    r = compute_carbon(inv, p)
    return clean({"tool": "carbon", "name": f.name, "markdown": carbon_markdown(r), "carbon": r, "params": {k: v for k, v in p.items() if k != "densityTable"},
                  "speciesList": sorted({t["species"] for t in inv["trees"] if t.get("dbh") is not None}),
                  "needsArea": any(not t["plotAreaM2"] > 0 for t in inv["trees"]),
                  "forestTypes": [{"id": k, "label": v["label"]} for k, v in CHAVE2005.items()], "zones": [{"id": z["id"], "label": z["label"], "rule": z["rule"]} for z in ROOT_SHOOT]})
