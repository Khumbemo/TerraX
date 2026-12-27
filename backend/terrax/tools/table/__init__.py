"""Weather & climate: tabular time series (CSV, TSV, Excel)."""

from __future__ import annotations

from ...processing.analysis import analyze_metric
from ...processing.report import table_ai_context, table_report, with_quality
from ...processing.table import read_table
from .. import tool
from ..common import clean
from ..context import ToolContext, ToolError


@tool("table")
def run(ctx: ToolContext, inputs: dict, params: dict) -> dict:
    f = ctx.file(inputs.get("file"))
    if f is None:
        raise ToolError("Choose a CSV, TSV or Excel file (.xlsx or .xls).")
    if f.kind != "table":
        # A damaged file was found out at upload, with what to do about it.
        raise ToolError(f.meta.get("error") or f"{f.name} is not a table TerraX can read (CSV, TSV or Excel).")
    t = read_table(f.path, f.name)
    focus = params.get("focus") or t.default_metric
    ctx.progress(0.4, "Computing statistics and trends")
    cols = t.numeric_columns()
    if not cols:
        found = ", ".join(c["name"] for c in t.columns[:8]) or "none"
        raise ToolError(f"{f.name} has no columns of numbers to analyse (found: {found}). A climate table needs a date column and at least one numeric column, such as rainfall or temperature.")
    done = {c: analyze_metric(t, c) for c in cols[:12]}
    analyses = {c: a.public() for c, a in done.items()}
    md = with_quality(table_report(t, focus, done), t.warnings)
    return clean({"tool": "weather", "name": f.name, "markdown": md, "extraContext": table_ai_context(t, md), "dataset": t.summary(), "focus": focus, "analyses": analyses})
