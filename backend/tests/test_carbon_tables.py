"""How a tree inventory is read from tables as people write them. Until January 2027 TerraX matched column titles by their first letters
and never looked at the values: 1,000 m² became 1 m², living trees were counted as dead, and plots of different sites were added up,
mostly without a word. The right answers are worked out here from Chave et al. (2014) eq. 4, not by the tool."""

from __future__ import annotations

import csv
import math
import subprocess
import sys
from datetime import date

import pytest

from terrax.local import run as local_run

T = [(14.0, 11.0), (22.0, 16.0), (31.0, 21.0), (46.0, 27.0)]


def agb(d: float, h: float, rho: float = 0.57) -> float:
    return 0.0673 * (rho * d * d * h) ** 0.976 / 1000


A = sum(agb(*t) for t in T)


def go(path, density=None, **params):
    inputs = {"file": str(path)} | ({"densityTable": str(density)} if density else {})
    return local_run("carbon", inputs, params).result["carbon"]


@pytest.fixture
def read(tmp_path):
    def run(header, rows, density: str | None = None, **params):
        p = tmp_path / "trees.csv"
        with p.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([header, *rows])
        if density is None:
            return go(p, **params)
        d = tmp_path / "density.csv"
        d.write_text(density, encoding="utf-8")
        return go(p, d, **params)

    return run


@pytest.fixture
def read_text(tmp_path):
    def run(text: str, **params):
        p = tmp_path / "trees.csv"
        p.write_text(text, encoding="utf-8")
        return go(p, **params)

    return run


def total(r) -> float:
    return r["measured"]["agb"]


def per_ha(r) -> float:
    assert r["perHa"], r["warnings"]
    return r["perHa"]["agb"]["mean"]


def near(x: float):
    return pytest.approx(x, rel=1e-6)


def told(r, *words: str) -> bool:
    return any(all(w.lower() in x.lower() for w in words) for x in r["warnings"])


# ── 1. Numbers ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("size", "m2"), [("1,000", 1000), ("2,500", 2500), ("10,000", 10000), ("1 000", 1000), ("1,000.0", 1000), ("400", 400), ("400.5", 400.5), ("1,000 m2", 1000), ("0.1 ha", 1000)])
def test_plot_sizes_with_a_thousands_mark_or_a_unit(read, size, m2):
    assert per_ha(read(["Plot", "Area_m2", "DBH", "Height"], [["A", size, *t] for t in T])) == near(A / (m2 / 1e4))


def test_a_comma_between_thousands_in_millimetres(read):
    r = read(["DBH (mm)", "Height"], [["950", 30], ["1,050", 32]])
    assert total(r) == near(agb(95, 30) + agb(105, 32))


@pytest.mark.parametrize(
    ("text", "right"),
    [
        ("Plot;Area_m2;DBH;Height\nA;1.000;14,5;11,2\nA;1.000;22,0;16,0\n", (agb(14.5, 11.2) + agb(22, 16)) / 0.1),  # a point between thousands beside decimal commas
        ("Plot;Area_ha;DBH;Height\nA;0,050;14,125;11,250\nA;0,050;22,375;16,500\n", (agb(14.125, 11.25) + agb(22.375, 16.5)) / 0.05),  # three decimals are no thousands here
        ("Plot;Area_ha;DBH;Height\nA;1,000;14,5;11,2\n", agb(14.5, 11.2)),
        ("Plot,Area_ha,DBH,Height\nA,0.125,14.125,11.250\n", agb(14.125, 11.25) / 0.125),
    ],
)
def test_decimal_commas_are_not_taken_for_thousands(read_text, text, right):
    assert per_ha(read_text(text)) == near(right)


@pytest.mark.parametrize(
    ("text", "right"),
    [
        # Heights cannot be 31,147 m, so the comma is a decimal mark in the whole file, and 2.500 a thousand.
        ("Plot;Area_m2;DBH;Height\nA;2.500;39,993;31,147\nA;2.500;55,486;28,203\n", (agb(39.993, 31.147) + agb(55.486, 28.203)) / 0.25),
        # 4.305,5642 shows both marks.
        ("Plot;Area (sq ft);GBH;Height\nA;4.305,5642;41,633;31,147\n", agb(41.633 / math.pi, 31.147) / 0.04),
        # A plot with trees is not 1 m² in size, whatever the decimal mark of the other columns.
        ("Plot;Area_m2;DBH;Height\nA;1,000;39,993;31,147\nA;1,000;22,5;20,0\n", (agb(39.993, 31.147) + agb(22.5, 20)) / 0.1),
    ],
)
def test_the_decimal_mark_is_settled_for_the_whole_file(read_text, text, right):
    assert per_ha(read_text(text)) == near(right)


def test_diameters_with_three_decimals_after_a_comma(read_text):
    assert total(read_text("DBH;Height\n14,125;11,250\n22,375;16,500\n")) == near(agb(14.125, 11.25) + agb(22.375, 16.5))


# ── 2, 3, 4. Which columns tell the plots apart ──────────────────────────────


@pytest.mark.parametrize("title", ["Site", "Transect", "Stand", "Block", "Sample plot", "Sampling unit", "Quadrat", "Plot", "Plot no", "Plot No.", "PlotID", "plot_id", "Plot (20 x 25 m)", "Subplot", "Permanent plot no", "Q#"])
def test_titles_that_name_a_plot(read, title):
    r = read([title, "Area_m2", "DBH", "Height"], [[q, 500, *t] for q in "ABC" for t in T])
    assert r["perHa"]["plots"] == 3 and per_ha(r) == near(3 * A / 0.15)


@pytest.mark.parametrize("group", ["Site", "Block", "Transect", "Stand", "Survey", "Location", "Village"])
def test_the_same_plot_number_at_different_places(read, group):
    r = read([group, "Plot", "Area_m2", "DBH", "Height"], [[s, p, 500, *t] for s in "XYZ" for p in (1, 2) for t in T])
    assert r["perHa"]["plots"] == 6 and per_ha(r) == near(6 * A / 0.3)
    assert told(r, "told apart", f"“{group}”", "“Plot”")


def test_the_condition_of_a_plot_is_no_plot_and_no_dead_tree(read):
    r = read(["Condition of plot", "Plot", "Area_m2", "DBH", "Height"], [["dead wood", 1, 500, *t] for t in T])
    assert per_ha(r) == near(A / 0.05)


def test_quadrats_numbered_again_in_each_plot(read):
    r = read(["Plot", "Quadrat", "Area_m2", "DBH", "Height"], [[p, q, 500, *t] for p in "AB" for q in (1, 2) for t in T])
    assert r["perHa"]["plots"] == 4 and per_ha(r) == near(4 * A / 0.2)


def test_a_plot_size_beside_quadrats_belongs_to_the_plot(read):
    """“Plot size” is the area of the plot, not of each of its quadrats."""
    r = read(["Plot", "Quadrat", "Plot size (m2)", "DBH", "Height"], [[p, q, 1000, *t] for p in "AB" for q in (1, 2) for t in T])
    assert r["perHa"]["plots"] == 2 and per_ha(r) == near(4 * A / 0.2)


@pytest.mark.parametrize("title", ["Surveyor", "Survey date", "Site index", "Plot slope", "Plot elevation", "Location"])
def test_other_columns_do_not_split_a_plot(read, title):
    """A note that changes from tree to tree, such as the surveyor or the place inside the plot, is no plot."""
    r = read([title, "Plot", "Area_m2", "DBH", "Height"], [["ab"[i % 2], 1, 500, *t] for i, t in enumerate(T)])
    assert r["perHa"]["plots"] == 1 and per_ha(r) == near(A / 0.05)


def test_without_a_plot_column_the_report_says_that_all_trees_are_one_plot(read):
    r = read(["Village", "Area_m2", "DBH", "Height"], [[q, 500, *t] for q in "ABC" for t in T])
    assert r["perHa"]["plots"] == 1 and told(r, "no plot column", "“Village”")
    assert told(read(["DBH", "Height"], T, plotAreaM2=500), "no plot column")


# ── 5, 6. Living and dead ────────────────────────────────────────────────────


@pytest.mark.parametrize("value", ["live", "Living", "L", "A", "Alive", "Healthy", "Good", "fair", "1", "Vivo", "live - leaning", "Alive (dead top)", "Damaged", "", "-"])
def test_living_trees_are_counted(read, value):
    assert total(read(["Status", "DBH", "Height"], [[value, *t] for t in T])) == near(A)


@pytest.mark.parametrize("value", ["dead", "D", "Dead-standing", "dead_fallen", "Standing dead", "Stump", "snag", "0", "Cut", "Missing", "not alive", "Muerto"])
def test_dead_trees_are_left_out(read, value):
    r = read(["Status", "DBH", "Height"], [["live" if i < 2 else value, *t] for i, t in enumerate(T)])
    assert total(r) == near(agb(*T[0]) + agb(*T[1])) and r["excluded"]["dead"] == 2


@pytest.mark.parametrize(
    ("title", "live", "dead"),
    [("Live/Dead", "Live", "Dead"), ("Live/Dead", "L", "D"), ("Alive", "yes", "no"), ("Alive", "1", "0"), ("Alive", "TRUE", "FALSE"), ("Alive?", "Y", "N"), ("Dead", "no", "yes"), ("Dead", "", "x"),
     ("Mortality", "alive", "dead"), ("Mortality", "0", "1"), ("Live status", "L", "D"), ("D/A", "A", "D"), ("Tree condition", "good", "dead"), ("Condition", "Poor", "Dead"), ("Health", "healthy", "dead"), ("Tree status", "A", "D"), ("Health status", "alive", "dead")],
)
def test_titles_that_say_which_trees_live(read, title, live, dead):
    r = read([title, "DBH", "Height"], [[live if i < 2 else dead, *t] for i, t in enumerate(T)])
    assert total(r) == near(agb(*T[0]) + agb(*T[1]))


def test_a_status_column_goes_before_a_health_column(read):
    r = read(["Health", "Status", "DBH", "Height"], [["good", "live" if i < 2 else "dead", *t] for i, t in enumerate(T)])
    assert total(r) == near(agb(*T[0]) + agb(*T[1]))


def test_unknown_words_about_the_state_of_a_tree_are_named(read):
    r = read(["Status", "DBH", "Height"], [["XB" if i == 0 else "live", *t] for i, t in enumerate(T)])
    assert total(r) == near(A) and told(r, "“Status”", "“XB”", "live")


def test_numbers_as_status_are_named(read):
    r = read(["Status", "DBH", "Height"], [[1, *T[0]], [1, *T[1]], [2, *T[2]], [3, *T[3]]])
    assert total(r) == near(agb(*T[0]) + agb(*T[1])) and told(r, "“Status”", "1 = live", "“2”")


def test_ratings_of_health_are_no_deaths_and_the_report_says_so(read):
    r = read(["Health", "DBH", "Height"], [[i + 1, *t] for i, t in enumerate(T)])
    assert total(r) == near(A) and told(r, "“Health”", "numbers")


# ── 7. Totals and means under the trees ──────────────────────────────────────


@pytest.mark.parametrize("label", ["Total", "TOTAL", "Mean", "Average", "Grand total", "Sub-total", "Sum", "Total (n=4)", "Plot A total", "Max", "SD"])
@pytest.mark.parametrize("place", [0, 1])
def test_rows_with_totals_or_means_are_no_trees(read, label, place):
    last = ["", "", sum(d for d, _ in T), sum(h for _, h in T)]
    last[place] = label
    r = read(["Tree no", "Species", "DBH", "Height"], [[i + 1, "x", *t] for i, t in enumerate(T)] + [last])
    assert r["live"]["trees"] == 4 and total(r) == near(A) and told(r, "total", f"“{label}”")


def test_people_and_species_whose_names_look_like_a_total_stay(read):
    r = read(["Observer", "Species", "DBH", "Height"], [["Max", "Maxillaria sumatrana", *t] for t in T])
    assert r["live"]["trees"] == 4 and not told(r, "total")


# ── 8. Which height ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("other", ["Height to first branch", "Crown base height", "Height of measurement (m)", "Measurement height", "Bole height", "Commercial height (m)", "Height to live crown", "DBH height", "Height class", "Clear bole ht", "Mean height", "Dominant height", "Stem height"])
@pytest.mark.parametrize("real", ["Height", "Total height", "Total height (m)", "Tree height (m)", "TreeHeight", "TotalHeight_m", "Height total", "Tot. ht"])
def test_the_height_of_the_whole_tree_is_used(read, other, real):
    assert total(read(["DBH", other, real], [[d, 1.3, h] for d, h in T])) == near(A)


@pytest.mark.parametrize("title", ["Bole height", "Crown base height"])
def test_a_height_of_part_of_the_tree_is_not_used(read, title):
    r = read(["DBH", title], [[d, h / 2] for d, h in T])
    assert r["equations"]["chave2014-h"] == 0 and told(r, f"“{title}”", "whole tree")


# ── 9. Trees in a row ────────────────────────────────────────────────────────


@pytest.mark.parametrize("title", ["Stems", "Stem count", "Tree count", "Individuals", "Frequency", "No. of stems", "Count"])
def test_titles_that_count_the_trees_of_a_row(read, title):
    r = read([title, "DBH", "Height"], [[3, *t] for t in T])
    assert total(r) == near(3 * A) and told(r, f"“{title}”", "12 stems")


@pytest.mark.parametrize("title", ["Stem no", "Stem number", "Frequency (%)", "Count date"])
def test_titles_that_do_not_count_trees(read, title):
    assert total(read([title, "DBH", "Height"], [[3, *t] for t in T])) == near(A)


def test_a_count_of_zero_is_no_tree_but_its_plot_stays(read):
    r = read(["Plot", "Area_m2", "Count", "DBH", "Height"], [["A", 500, 1, *t] for t in T] + [["B", 500, 0, 30, 20]])
    assert r["live"]["trees"] == 4 and r["perHa"]["plots"] == 2 and per_ha(r) == near(A / 0.1)
    assert told(r, "count of 0")


def test_a_count_column_that_is_never_filled_in_is_not_used(read):
    r = read(["Count", "DBH", "Height"], [[0, *t] for t in T])
    assert total(r) == near(A) and told(r, "“Count”", "0 in every row")


def test_fractions_are_no_counts(read):
    r = read(["Frequency", "DBH", "Height"], [[f, *t] for f, t in zip((0.5, 0.25, 0.125, 0.125), T, strict=True)])
    assert total(r) == near(A) and told(r, "“Frequency”", "fractions")


# ── 10, 11. Units ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("title", "m2"),
    [("Plot size", 1), ("Plot size (m2)", 1), ("Plot Size (m²)", 1), ("Size", 1), ("Area (sq m)", 1), ("Area (m^2)", 1), ("Quadrat size (m2)", 1), ("PlotArea", 1), ("AreaHa", 1e4), ("area_ha", 1e4), ("plotareaha", 1e4),
     ("Area (ha)", 1e4), ("Area (sq ft)", 0.09290304), ("Area (ft²)", 0.09290304), ("Plot area sqft", 0.09290304), ("Area (ac)", 4046.8564224), ("Plot area (acres)", 4046.8564224)],
)
@pytest.mark.parametrize("before", [True, False])
def test_titles_and_units_of_the_plot_size(read, title, m2, before):
    rows = [[500 / m2, "A", *t] if before else ["A", 500 / m2, *t] for t in T]
    r = read([title, "Plot No", "DBH", "Height"] if before else ["Plot No", title, "DBH", "Height"], rows)
    assert per_ha(r) == near(A / 0.05) and [p["plot"] for p in r["plots"]] == ["A"]


@pytest.mark.parametrize("title", ["Size class", "Area name", "Basal area", "Crown area (m2)", "Site area (ha)", "Total area", "Forest area (ha)"])
def test_titles_that_are_no_plot_size(read, title):
    r = read(["Plot", title, "Area_m2", "DBH", "Height"], [["A", 3, 500, *t] for t in T])
    assert per_ha(r) == near(A / 0.05)
    assert read(["Plot", title, "DBH", "Height"], [["A", 3, *t] for t in T])["perHa"] is None


@pytest.mark.parametrize(
    ("dt", "ht", "d", "h"),
    [("DBH", "HeightFt", 1, 1 / 0.3048), ("DBHin", "Height", 1 / 2.54, 1), ("dbhin", "heightft", 1 / 2.54, 1 / 0.3048), ("DBH in", "Height in m", 1 / 2.54, 1), ("DBHmm", "Ht_m", 10, 1),
     ("Diameter measured in plot", "Height", 1, 1), ("DBH in 2020", "Height", 1, 1), ("DBH at 4.5 ft", "Height", 1, 1), ("DBH at 4.5 ft (in)", "Height", 1 / 2.54, 1), ("dbh_1_3_m", "Height", 1, 1), ("DBH_m", "Height", 0.01, 1),
     ("Girth (ft)", "Height", math.pi / 30.48, 1), ("Girth (feet)", "Height", math.pi / 30.48, 1), ("GBH_m", "Height", math.pi / 100, 1), ("Girth (cm)", "Height", math.pi, 1)],
)
def test_units_in_the_titles_of_diameters_and_heights(read, dt, ht, d, h):
    assert total(read([dt, ht], [[a * d, b * h] for a, b in T])) == near(A)


@pytest.mark.parametrize(("units", "d", "h"), [(["", "cm", "m"], 1, 1), (["", "mm", "m"], 10, 1), (["-", "(in)", "(ft)"], 1 / 2.54, 1 / 0.3048)])
def test_a_row_of_units_under_the_titles(read, units, d, h):
    r = read(["Species", "DBH", "Height"], [units] + [["x", a * d, b * h] for a, b in T])
    assert total(r) == near(A) and not told(r, "not a number")


def test_a_row_of_units_gives_the_plot_size_too(read):
    assert per_ha(read(["Plot", "Area", "DBH", "Height"], [["", "ha", "cm", "m"]] + [["A", 0.05, *t] for t in T])) == near(A / 0.05)


# ── 12, 13. Finding the table ────────────────────────────────────────────────


@pytest.mark.parametrize("title", ["D", "D (cm)", "Dia", "Dia (cm)", "DAP", "DAP (cm)", "DHP", "Diam", "D1.3", "Tree DBH (cm)", "DBHOB", "DBHob (cm)", "Diametre", "Tree diameter (cm)", "Trunk diameter"])
def test_short_titles_of_a_diameter_are_enough(read, title):
    assert total(read([title, "Height"], T)) == near(A)


def test_a_stand_table_by_diameter_class(read):
    """The middle of each class and the number of its trees; a column of real diameters goes first."""
    assert total(read(["DBH class", "N", "Height"], [[d, 3, h] for d, h in T])) == near(3 * A)
    assert total(read(["DBH class", "DBH", "Height"], [[99, *t] for t in T])) == near(A)


@pytest.mark.parametrize(
    "above",
    ["DBH was taken at 1.3 m with a tape\n", "DBH measured with a tape, heights with a clinometer\n", "DBH in cm; height in m; trees from 5 cm\n", "Kohima forest\nDiameter at 1.3 m\n\n"],
)
def test_sentences_above_the_table(read_text, above):
    assert total(read_text(above + "Tree,DBH,Height\n" + "".join(f"{i + 20},{d},{h}\n" for i, (d, h) in enumerate(T)))) == near(A)


def test_a_dead_tree_marked_d_in_the_first_row_is_no_header(read):
    r = read(["Tree", "Status", "DBH", "Height"], [[i, "D" if i == 0 else "L", *t] for i, t in enumerate(T)])
    assert total(r) == near(A - agb(*T[0]))


def test_dashes_in_the_first_column_do_not_end_the_table(read):
    rows = [["a", *T[0]], ["---", *T[1]], ["---", "---", "---"], ["c", *T[2]], ["d", *T[3]]]
    assert total(read(["Tag", "DBH", "Height"], rows)) == near(A)


# ── 14. Worksheets ───────────────────────────────────────────────────────────


def _book(path, sheets):
    import openpyxl

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    wb.save(path)
    return path


def test_other_worksheets_with_trees_are_named(tmp_path):
    head = ["DBH", "Height"]
    r = go(_book(tmp_path / "b.xlsx", [("Plot 1", [head, *T[:2]]), ("Plot 2", [head, *T[2:]]), ("Notes", [["Kohima"]])]))
    assert total(r) == near(agb(*T[0]) + agb(*T[1])) and told(r, "worksheet", "“Plot 1”", "“Plot 2”") and not told(r, "“Notes”")


def test_the_worksheet_with_the_trees_is_found(tmp_path):
    r = go(_book(tmp_path / "b.xlsx", [("Notes", [["DBH was taken at 1.3 m"], ["Kohima"]]), ("Trees", [["DBH", "Height"], *T])]))
    assert total(r) == near(A) and told(r, "worksheet", "“Trees”")


# ── 15. Units and words beside the numbers ───────────────────────────────────


@pytest.mark.parametrize("form", ["{} m", "{}m", "{} metres", "~{}", "{}*"])
def test_heights_with_a_unit_beside_them(read, form):
    assert total(read(["DBH", "Height"], [[d, form.format(h)] for d, h in T])) == near(A)


def test_the_unit_beside_a_number_goes_before_the_unit_of_the_title(read):
    r = read(["DBH", "Height (m)"], [[f"{d * 10} mm", f"{h / 0.3048} ft"] for d, h in T])
    assert total(r) == near(A) and told(r, "beside the number")


def test_heights_that_are_no_numbers_are_told(read):
    r = read(["DBH", "Height"], [[*T[0]], [*T[1]], [31, "tall"], [46, "20-25"]])
    assert told(r, "2 heights", "“tall”")


# ── 16. Species ──────────────────────────────────────────────────────────────

WD = "Species,Wood density\nShorea robusta,0.72\nShorea assamica,0.5\nTectona grandis,0.6\n"


def test_genus_and_species_in_two_columns(read):
    r = read(["Genus", "Species", "DBH", "Height"], [["Shorea", "robusta", *t] for t in T], density=WD)
    assert total(r) == near(sum(agb(*t, 0.72) for t in T)) and [s["species"] for s in r["species"]] == ["Shorea robusta"]


@pytest.mark.parametrize("title", ["Species", "Tree species", "Species name", "Scientific name", "Botanical name", "Name of species", "Tree_species"])
def test_titles_of_the_species(read, title):
    assert total(read([title, "DBH", "Height"], [["Shorea robusta", *t] for t in T], density=WD)) == near(sum(agb(*t, 0.72) for t in T))


def test_a_full_name_beside_the_genus_stays_as_it_is(read):
    r = read(["Genus", "Species", "DBH", "Height"], [["Shorea", "Shorea robusta", *T[0]], ["Tectona", "", *T[1]], ["Shorea", "sp.", *T[2]]], density=WD)
    assert total(r) == near(agb(*T[0], 0.72) + agb(*T[1], 0.6) + agb(*T[2], 0.61))


def test_a_density_table_with_genus_and_species_apart(read):
    r = read(["Species", "DBH", "Height"], [["Shorea robusta", *t] for t in T], density="Genus,Species,Wood density\nShorea,robusta,0.72\n")
    assert total(r) == near(sum(agb(*t, 0.72) for t in T))


# ── 17. Trees measured more than once ────────────────────────────────────────


@pytest.mark.parametrize(("title", "old", "new"), [("Year", 2018, 2023), ("Census", 1, 2), ("Survey year", 2018, 2023), ("Date", "2018-03-04", "2023-03-09"), ("Survey", 2018, 2023)])
def test_only_the_last_survey_of_the_same_trees_counts(read, title, old, new):
    rows = [[y, 1, 500, i, "x", d * k, h] for y, k in ((old, 0.9), (new, 1.0)) for i, (d, h) in enumerate(T)]
    r = read([title, "Plot", "Area_m2", "Tree", "Species", "DBH", "Height"], rows)
    assert per_ha(r) == near(A / 0.05) and told(r, f"“{title}”", "more than once", "last")


def test_plots_surveyed_in_different_years_all_count(read):
    rows = [[y, p, 500, i, *t] for y, p in ((2018, "A"), (2023, "B")) for i, t in enumerate(T)]
    r = read(["Year", "Plot", "Area_m2", "Tree", "DBH", "Height"], rows)
    assert per_ha(r) == near(2 * A / 0.1) and not told(r, "more than once")


def test_tree_numbers_used_again_for_other_trees_are_no_second_survey(read):
    rows = [[2018, i, "x", *t] for i, t in enumerate(T)] + [[2023, i, "y", *t] for i, t in enumerate(reversed(T))]
    r = read(["Year", "Tree", "Species", "DBH", "Height"], rows)
    assert total(r) == near(2 * A) and told(r, "“Year”", "added together")


def test_two_years_without_tree_numbers_are_told(read):
    rows = [[y, 1, 500, *t] for y in (2018, 2023) for t in T]
    assert told(read(["Year", "Plot", "Area_m2", "DBH", "Height"], rows), "“Year”", "added together")


def test_the_last_of_several_diameter_columns(read):
    r = read(["DBH 2018", "DBH 2023", "Height 2018", "Height 2023"], [[d * 0.9, d, h * 0.9, h] for d, h in T])
    assert total(r) == near(A) and told(r, "“DBH 2018”", "“DBH 2023”")


def test_a_second_diameter_column_is_named(read):
    r = read(["DBH1", "DBH2", "Height"], [[d, 9, h] for d, h in T])
    assert total(r) == near(A) and told(r, "“DBH2”", "not used")


# ── 18. Written once, meant for the rows below ───────────────────────────────


def test_a_plot_name_in_its_first_row_only(read):
    r = read(["Plot", "Area_m2", "DBH", "Height"], [[p if i == 0 else "", 500, *t] for p in "AB" for i, t in enumerate(T)])
    assert r["perHa"]["plots"] == 2 and per_ha(r) == near(2 * A / 0.1) and told(r, "6 rows", "plot", "above")


def test_site_and_plot_in_their_first_row_only(read):
    rows = [["XY"[s] if p == 0 and i == 0 else "", p + 1 if i == 0 else "", 500, *t] for s in range(2) for p in range(2) for i, t in enumerate(T)]
    r = read(["Site", "Plot", "Area_m2", "DBH", "Height"], rows)
    assert [p["plot"] for p in r["plots"]] == ["X · 1", "X · 2", "Y · 1", "Y · 2"] and per_ha(r) == near(4 * A / 0.2)


@pytest.mark.parametrize("where", [0, 2])
def test_a_plot_size_in_one_row_of_the_plot(read, where):
    r = read(["Plot", "Area_m2", "DBH", "Height"], [[p, 500 if i == where else "", *t] for p in "AB" for i, t in enumerate(T)])
    assert per_ha(r) == near(2 * A / 0.1)


# ── 19. Wood density ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(("title", "k"), [("Wood density", 1), ("Wood density (g/cm3)", 1), ("WD", 1), ("WSG", 1), ("wood_density", 1), ("Specific gravity", 1), ("Wood density (kg/m3)", 1000)])
def test_the_wood_density_column_of_the_inventory(read, title, k):
    r = read(["Species", "DBH", "Height", title], [["x", *t, 0.8 * k] for t in T])
    assert total(r) == near(sum(agb(*t, 0.8) for t in T)) and r["species"][0]["densityFrom"] == "inventory"


def test_trees_without_their_own_density_use_the_table(read):
    rows = [["Shorea robusta", *t, 0.8 if i < 2 else ""] for i, t in enumerate(T)]
    r = read(["Species", "DBH", "Height", "Wood density"], rows, density=WD)
    assert total(r) == near(agb(*T[0], 0.8) + agb(*T[1], 0.8) + agb(*T[2], 0.72) + agb(*T[3], 0.72))


def test_a_density_typed_in_goes_first(read):
    assert total(read(["Species", "DBH", "Height", "WD"], [["x", *t, 0.8] for t in T], densities={"x": 0.6})) == near(sum(agb(*t, 0.6) for t in T))


@pytest.mark.parametrize("values", [(7, 7, 7, 7), (0.8, 0.8, 0.8, 45)])
def test_impossible_wood_densities_are_told(read, values):
    r = read(["Species", "DBH", "Height", "Wood density"], [["x", *t, v] for t, v in zip(T, values, strict=True)])
    assert total(r) == near(sum(agb(*t, v if v < 1.5 else 0.57) for t, v in zip(T, values, strict=True))) and told(r, "“Wood density”", "0.08")


@pytest.mark.parametrize(
    "head",
    ["Species,Wood density SD,Wood density", "Species,Wood density SD,Wood density (g/cm3)", "Species,Density n,Density (g/cm3)", "Species,WD SE,WD mean", "Species,sdWD,meanWD", "Species,Wood density source,Wood density", "Species,Number of densities,Density"],
)
def test_the_spread_or_source_of_a_density_is_not_the_density(read, head):
    assert total(read(["Species", "DBH", "Height"], [["Shorea robusta", *t] for t in T], density=head + "\nShorea robusta,0.1,0.72\n")) == near(sum(agb(*t, 0.72) for t in T))


# ── 20, 21. Height model and diameter classes ────────────────────────────────


def test_a_height_model_needs_twenty_measured_trees_not_twenty_stems(read):
    few = read(["Count", "DBH", "Height"], [[10, 12, 10], [10, 20, 15], [10, 30, 20], [1, 25, ""]])
    assert few["equations"]["chave2014-hd"] == 0 and few["equations"]["chave2005"] == 1
    many = read(["Count", "DBH", "Height"], [[2, 10 + i, 8 + i * 0.6 + i % 3] for i in range(20)] + [[1, 25, ""]])
    assert many["equations"]["chave2014-hd"] == 1 and any("fitted to the 20 measured trees" in n for n in many["notes"])


def test_trees_under_5_cm_have_a_diameter_class(read):
    r = read(["DBH", "Height"], [[2, 3], [3, 4], *T], minDbh=1)
    assert sum(c["trees"] for c in r["diameterClasses"]) == 6 and r["diameterClasses"][0]["label"] == "< 5" and r["diameterClasses"][0]["trees"] == 2
    assert read(["DBH", "Height"], T)["diameterClasses"][0]["label"] == "5–10"


# ── 22. Limits that the report must name ─────────────────────────────────────


def test_no_measured_height_is_told_with_its_error(read):
    assert told(read(["DBH"], [[d] for d, _ in T]), "no tree has a measured height", "diameter-only", "31 %")
    assert told(read(["DBH", "Height"], [[d, ""] for d, _ in T]), "no tree has a measured height")
    assert not told(read(["DBH", "Height"], T), "no tree has a measured height")


@pytest.mark.parametrize("zone", ["temp-broadleaf", "temp-conifer"])
def test_tropical_equations_in_temperate_forest_are_told(read, zone):
    assert told(read(["DBH", "Height"], T, rootShoot=zone), "tropical", "temperate", "too high")
    assert not told(read(["DBH", "Height"], T), "temperate")


def test_the_preset_wood_density_is_told(read):
    assert told(read(["Species", "DBH", "Height"], [["x", *t] for t in T]), "4 of 4 trees", "0.57")
    assert not told(read(["Species", "DBH", "Height"], [["x", *t] for t in T], densities={"x": 0.6}), "0.57")


def test_one_plot_gives_no_range_between_plots(read):
    one = read(["Plot", "Area_m2", "DBH", "Height"], [["A", 500, *t] for t in T])
    assert told(one, "only one plot", "range")
    assert not told(read(["Plot", "Area_m2", "DBH", "Height"], [[p, 500, *t] for p in "AB" for t in T]), "only one plot")


def test_trees_thicker_than_every_measured_one_are_told(read):
    thin = [[5 + i * 0.5, round((5 + i * 0.5) * 0.9 + (i % 5 - 2) * 0.6, 1)] for i in range(24)]
    assert told(read(["DBH", "Height"], [*thin, [90, ""]]), "1 tree", "16.5 cm", "too low")
    assert not told(read(["DBH", "Height"], [*thin, [12, ""]]), "too low")


# ── Forest-Capture files keep their own rules ────────────────────────────────


def test_forest_capture_stems_and_places_do_not_change_its_plots(read):
    head = ["Survey", "Date", "Location", "Q#", "Size", "Species", "Status", "Abundance", "Stems", "DBH", "DBH_MeasHt", "GBH", "Height", "CrownDiam"]
    rows = [["S", date(2025, 3, 14), "north" if i % 2 else "south", q, 400, "x", "live", 5, 3, d, 1.3, 0, h, 4] for q in (1, 2) for i, (d, h) in enumerate(T)]
    r = read(head, rows)
    assert r["format"] == "Forest-Capture" and r["live"]["trees"] == 8 and r["perHa"]["plots"] == 2 and per_ha(r) == near(2 * A / 0.08)


# ── Titles made to keep the server busy ──────────────────────────────────────


@pytest.mark.parametrize("title", ["area" + "m" * 60 + "x", "(" * 50_000, "DBH" + "(" * 50_000, "plot" * 2_000, "total " * 10_000, "1 " * 30_000 + "x"])
def test_no_title_takes_long_to_read(title):
    code = f"from terrax.tools.carbon.inventory import parse_inventory as p; t = {title!r}; p([[t, 'DBH', 'Plot ' + t], [t, '20', t], ['1', '30', '1']], 'x')"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=10)  # most of it is the start of Python
