"""Which column of a tree table is read as what. Until January 2027 a column "No." (11, 12, 13) was read as the number of stems in each row: 3 trees became 36, and 1.56 t of biomass 19.8 t, without a word."""

from __future__ import annotations

import csv
import math

import pytest

from terrax.local import run as local_run

TREES = [(12.0, 10.0), (25.0, 18.0), (40.0, 24.0)]
AGB = sum(0.0673 * (0.57 * d * d * h) ** 0.976 for d, h in TREES) / 1000  # Chave et al. 2014, eq. 4


def _carbon(tmp_path, header, rows):
    p = tmp_path / "trees.csv"
    with p.open("w", newline="") as f:
        csv.writer(f).writerows([header, *rows])
    return local_run("carbon", {"file": str(p)}, {}).result["carbon"]


def _with(tmp_path, title, values=(11, 12, 13), first=True):
    """The three trees with one more column, before or after the others."""
    rows = [[v, "x", d, h] if first else ["x", d, h, v] for v, (d, h) in zip(values, TREES, strict=True)]
    return _carbon(tmp_path, [title, "Species", "DBH", "Height"] if first else ["Species", "DBH", "Height", title], rows)


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("title", ["No.", "No", "no", "NO.", "Nr", "Nr.", "Number", "Num", "N°", "Nº", "№", "Notes", "Northing", "N (m)", "N_utm", "Nest", "Country", "County", "Country code"])
def test_a_column_that_is_no_count_does_not_multiply_the_trees(tmp_path, title, first):
    r = _with(tmp_path, title, first=first)
    assert r["live"]["trees"] == 3 and r["measured"]["agb"] == pytest.approx(AGB, rel=1e-6)


@pytest.mark.parametrize("title", ["Count", "Abundance", "N", "n", "Trees", "Count of stems", "No. of trees", "No of stems", "Number of trees", "number_of_individuals", "N trees", "N_stems", "Nr of trees", "N° of trees", "Num trees"])
def test_a_column_of_stems_per_row_still_counts_and_the_report_says_so(tmp_path, title):
    r = _with(tmp_path, title, (2, 1, 5))
    assert r["live"]["trees"] == 8
    told = [w for w in r["warnings"] if f"“{title}”" in w]
    assert len(told) == 1 and "number of stems" in told[0] and "8 stems in 3 rows with a diameter" in told[0]


def test_nothing_is_said_about_counts_of_one(tmp_path):
    assert not [w for w in _with(tmp_path, "Count", (1, 1, 1))["warnings"] if "Count" in w]


@pytest.mark.parametrize("values", [(1, 2, 3), (11, 12, 13)])
def test_a_column_n_that_numbers_the_rows_is_no_count(tmp_path, values):
    r = _with(tmp_path, "N", values)
    assert r["live"]["trees"] == 3
    assert [w for w in r["warnings"] if "“N”" in w and "numbers the rows" in w]


def test_numbering_that_starts_again_in_each_plot_is_no_count(tmp_path):
    rows = [[p, n, "x", 20, 15] for p, k in (("A", 4), ("B", 3)) for n in range(1, k + 1)]
    assert _carbon(tmp_path, ["Plot", "N", "Species", "DBH", "Height"], rows)["live"]["trees"] == 7


def test_n_beside_e_is_a_coordinate(tmp_path):
    rows = [[600000 + i, 2850000 - 7 * i, "x", d, h] for i, (d, h) in enumerate(TREES)]
    assert _carbon(tmp_path, ["E", "N", "Species", "DBH", "Height"], rows)["live"]["trees"] == 3


@pytest.mark.parametrize("title", ["District", "Distance", "Date", "Density", "Dead", "DNA"])
def test_a_title_that_begins_with_d_is_no_diameter(tmp_path, title):
    """With girth only, the first column beginning with D gave the diameter."""
    r = _carbon(tmp_path, [title, "Species", "GBH", "Height"], [[7, "x", d * math.pi, h] for d, h in TREES])
    assert r["measured"]["agb"] == pytest.approx(AGB, rel=1e-6)


@pytest.mark.parametrize("title", ["D", "D (cm)", "D_cm", "Dcm", "D130", "D1.3", "DAP", "DHP (cm)", "Dia", "Diam", "Diam. (cm)", "Diameter"])
def test_short_titles_of_a_diameter_are_still_read(tmp_path, title):
    r = _carbon(tmp_path, [title, "GBH", "Species", "Height"], [[d, "", "x", h] for d, h in TREES])
    assert r["measured"]["agb"] == pytest.approx(AGB, rel=1e-6)


@pytest.mark.parametrize("title", ["Habitat", "Health", "Hectare", "House"])
def test_a_title_that_begins_with_h_is_no_height(tmp_path, title):
    r = _carbon(tmp_path, [title, "Species", "DBH"], [[2, "x", d] for d, _ in TREES])
    assert r["equations"]["chave2014-h"] == 0 and any("No height column" in w for w in r["warnings"])


@pytest.mark.parametrize("title", ["H", "H (m)", "H_m", "Hm", "Ht", "Ht (m)", "HT_m", "Htot", "H_total", "H tot", "Hgt", "Hauteur", "Höhe (m)", "Height", "Heights (m)"])
def test_short_titles_of_a_height_are_still_read(tmp_path, title):
    r = _carbon(tmp_path, ["Species", "DBH", title], [["x", d, h] for d, h in TREES])
    assert r["measured"]["agb"] == pytest.approx(AGB, rel=1e-6)


def test_short_titles_keep_their_units(tmp_path):
    r = _carbon(tmp_path, ["Species", "DBH", "Ht (ft)"], [["x", d, h / 0.3048] for d, h in TREES])
    assert r["measured"]["agb"] == pytest.approx(AGB, rel=1e-6)


@pytest.mark.parametrize("title", ["Trees per ha", "Trees/ha", "N/ha", "No. of plots", "Number of branches", "Nr Tree", "No. tree"])
def test_other_numbers_about_trees_are_no_count(tmp_path, title):
    assert _with(tmp_path, title)["live"]["trees"] == 3


def test_a_table_of_size_classes_keeps_its_counts(tmp_path):
    """Counts that rise from row to row are no numbering unless each is one more than the last."""
    r = _carbon(tmp_path, ["Species", "DBH", "Height", "N"], [["x", 60, 30, 1], ["x", 40, 24, 3], ["x", 20, 15, 9], ["x", 10, 9, 22]])
    assert r["live"]["trees"] == 35


def test_a_real_count_column_is_used_beside_tree_numbers(tmp_path):
    rows = [[i, "x", d, h, 2] for i, (d, h) in enumerate(TREES, 1)]
    r = _carbon(tmp_path, ["No.", "Species", "DBH", "Height", "Count"], rows)
    assert r["live"]["trees"] == 6 and r["measured"]["agb"] == pytest.approx(2 * AGB, rel=1e-6)
